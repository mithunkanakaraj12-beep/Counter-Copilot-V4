"""Builds the 30-case benchmark fixtures and report from benchmark/ground_truth.json.

Usage: python build_benchmark.py [--check]

Each case gets label.proposal.json (the expected model output) and reference.grounded.json
(the reference grounding of that proposal). input.eml is read and checked, never written.
The build fails if the reference rules do not reproduce the expected labels. No model is
run here, and nothing here scores a model.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections import Counter
from pathlib import Path

import models as m
from reference import email_derivation, grounding

HERE = Path(__file__).resolve().parent
DIRECTORY = HERE / "benchmark"
CANONICAL = DIRECTORY / "ground_truth.json"
REPORT = HERE.parents[1] / "docs" / "BENCHMARK_COMPATIBILITY.md"
# Seeds the identifiers in the grounded fixtures so that rebuilding is repeatable.
NAMESPACE = uuid.UUID("5b0f0c1e-6c2a-4a43-9d0e-6f0f3a1c0d02")
# The parts of an evidence item that a model produces. Offsets are computed by the server.
EVIDENCE_KEYS = ("source", "quote", "occurrence", "role")


def canonical() -> dict:
    return json.loads(CANONICAL.read_text(encoding="utf-8"))


def folder(case: dict) -> Path:
    return DIRECTORY / "cases" / f"TC-{int(case['id']):03d}"


def proposed_evidence(items: list[dict]) -> list[dict]:
    """Copies each quote with its stated role. Nothing is derived from quote order."""
    return [{key: item[key] for key in EVIDENCE_KEYS} for item in items]


def proposal(case: dict) -> dict:
    """The expected model output. Job details are unscored and left missing."""
    unscored = {
        "state": "missing",
        "value": None,
        "candidates": [],
        "ambiguity_reason": None,
        "evidence": [],
    }
    return {
        "schema_version": "0.1",
        "classification": case["classification"],
        "lines": [
            {
                "source_evidence": proposed_evidence(line["source_evidence"]),
                **{
                    name: {
                        "state": line[name]["state"],
                        "value": line[name]["value"],
                        "candidates": list(line[name]["candidates"]),
                        "ambiguity_reason": line[name]["ambiguity_reason"],
                        "evidence": proposed_evidence(line[name]["evidence"]),
                    }
                    for name in m.LINE_FIELDS
                },
            }
            for line in case["lines"]
        ],
        "job_details": {name: dict(unscored) for name in m.JOB_FIELDS},
        "multiple_jobs_evidence": [],
    }


def ground(case: dict, raw: bytes, data: dict) -> m.GroundedProposal:
    parsed = email_derivation.derive_email(raw)
    if parsed.body_text != case["email_text"]:
        raise AssertionError(f"case {case['id']}: input.eml differs from the email text")
    number = int(case["id"])
    source = grounding.Source.from_parsed(uuid.uuid5(NAMESPACE, f"message-{number}"), parsed)
    return grounding.ground_proposal(source, data, uuid.uuid5(NAMESPACE, f"run-{number}"))


def plain(value):
    return value.text if isinstance(value, m.Dimensions) else value


def expected_evidence(items: list[dict]) -> list[tuple]:
    return [
        (i["source"], i["quote"], i["role"], i["reference"]["start"], i["reference"]["end"])
        for i in items
    ]


def found_evidence(items) -> list[tuple]:
    return [(e.source, e.quote, e.role, e.start, e.end) for e in items]


def differences(case: dict, grounded: m.GroundedProposal) -> list[str]:
    """How a grounded result departs from the expected case. Empty means reproduced."""
    out = []
    if grounded.classification != case["classification"]:
        out.append("classification")
    if len(grounded.lines) != len(case["lines"]):
        out.append("line count")
    for number, (result, line) in enumerate(zip(grounded.lines, case["lines"]), 1):
        if found_evidence(result.source_evidence) != expected_evidence(line["source_evidence"]):
            out.append(f"line {number} source evidence")
        for name in m.LINE_FIELDS:
            record, label = getattr(result, name), line[name]
            reason = record.ambiguity_reason.value if record.ambiguity_reason else None
            found = (
                record.state,
                plain(record.value),
                reason,
                [plain(c) for c in record.candidates],
                found_evidence(record.evidence),
            )
            expected = (
                label["state"],
                label["value"],
                label["ambiguity_reason"],
                label["candidates"],
                expected_evidence(label["evidence"]),
            )
            if found != expected:
                out.append(f"line {number} {name}")
    if sorted(w.code.value for w in grounded.warnings) != sorted(case["reference_warnings"]):
        out.append("reference warnings")
    return out


def run() -> tuple[dict[Path, bytes], dict]:
    benchmark = canonical()
    files: dict[Path, bytes] = {}
    cases = []
    for case in benchmark["cases"]:
        data = proposal(case)
        grounded = ground(case, (folder(case) / "input.eml").read_bytes(), data)
        if wrong := differences(case, grounded):
            raise AssertionError(f"case {case['id']}: reference rules differ on {wrong}")
        files[folder(case) / "label.proposal.json"] = dump(data)
        files[folder(case) / "reference.grounded.json"] = dump(grounded.model_dump(mode="json"))
        cases.append(
            {
                "id": case["id"],
                "directory": folder(case).name,
                "category": case["category"],
                "classification": case["classification"],
                "material_lines": len(case["lines"]),
                "field_quotes": sum(
                    len(line[name]["evidence"]) for line in case["lines"] for name in m.LINE_FIELDS
                ),
                "line_source_quotes": sum(len(line["source_evidence"]) for line in case["lines"]),
                "reference_warnings": case["reference_warnings"],
                "application_warnings": case["application_warnings"],
                "attachment_warnings_scored": case["attachment_warnings_scored"],
                "source_only": case["source_only"],
                "contextual_only": case["contextual_only"],
                "reference_reproduced": True,
            }
        )
    summary = {
        "benchmark_revision": benchmark["revision"],
        "benchmark_status": benchmark["status"],
        "grounding_version": grounding.GROUNDING_VERSION,
        "cases": len(cases),
        "cases_reproduced_by_reference_rules": sum(c["reference_reproduced"] for c in cases),
        "classifications": dict(sorted(Counter(c["classification"] for c in cases).items())),
        "material_lines": sum(c["material_lines"] for c in cases),
        "field_quotes": sum(c["field_quotes"] for c in cases),
        "line_source_quotes": sum(c["line_source_quotes"] for c in cases),
        "cases_with_untested_application_warnings": [
            c["id"] for c in cases if c["application_warnings"]
        ],
        "model_evaluation_performed": benchmark["model_evaluation"]["performed"],
    }
    report = {"summary": summary, "cases": cases}
    files[DIRECTORY / "compatibility.json"] = dump(report)
    files[REPORT] = markdown(benchmark, report).encode("utf-8")
    return files, report


def dump(data) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def listed(values) -> str:
    return ", ".join(f"`{v}`" for v in values) or "none"


def markdown(benchmark: dict, report: dict) -> str:
    summary, policy = report["summary"], benchmark["scoring_policy"]
    approval = benchmark["approval"]
    classes = ", ".join(f"{name} {count}" for name, count in summary["classifications"].items())
    out = [
        "# Benchmark reference report",
        "",
        "Generated by `contracts/v0_1/build_benchmark.py`. Do not edit by hand.",
        "",
        f"Ground truth: `contracts/v0_1/benchmark/ground_truth.json`, revision {benchmark['revision']}, "
        f"approved by the {approval['approved_by']} on {approval['date']} ({approval['decision']}).",
        "",
        "**No AI model has been evaluated, and no scorer is implemented.** This report shows that the",
        "approved labels fit the v0.1 proposal schema and are reproduced by the reference grounding",
        "rules. It is not an accuracy result.",
        "",
        "## Result",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Cases reproduced by the reference rules | {summary['cases_reproduced_by_reference_rules']} of {summary['cases']} |",
        f"| Classifications | {classes} |",
        f"| Expected material lines | {summary['material_lines']} |",
        f"| Field evidence quotes | {summary['field_quotes']} |",
        f"| Line source quotes | {summary['line_source_quotes']} |",
        f"| Cases with application warnings (untested) | {', '.join(summary['cases_with_untested_application_warnings'])} |",
        "",
        "Compared for each case: classification, line count, line sources, and each field's state,",
        "value, ambiguity reason, candidates and evidence (source, quote, role and exact offsets),",
        "plus reference warnings. Occurrence is checked through the offsets it selects.",
        "",
        "## Approved scoring policy (recorded, not implemented)",
        "",
        f"- Evidence is compared on {', '.join(policy['evidence_compared_on'])}. Roles must match exactly.",
        f"- {policy['line_matching']}",
        f"- Line source evidence: {policy['line_source_evidence'].lower()}",
        f"- Material-line recall denominator: {policy['material_line_recall_denominator']}.",
        f"- Not scored: {'; '.join(policy['not_scored'])}.",
        f"- Attachment warnings are not scored for cases {' and '.join(policy['attachment_warnings_not_scored'])}.",
        f"- `supports` on an ambiguous field: {policy['supports_on_ambiguous_field']}",
        f"- Accuracy thresholds ({policy['accuracy_thresholds']['decision']}) stay open until "
        f"{policy['accuracy_thresholds']['until']}.",
        "",
        "## Known limitations",
        "",
        *[f"- {text}" for text in benchmark["known_limitations"]],
        "",
        "## Superseded material",
        "",
        f"`{benchmark['supersedes']['file']}` holds the original labels. It is unchanged, kept as "
        "historical evidence, and superseded",
        "by this benchmark. Earlier versions of this report compared those labels with the contract;",
        "they are superseded too and remain in git history (last at commit `92a50a1`).",
        "",
        "## Cases",
        "",
        "| Case | Classification | Lines | Reference warnings | Application warnings (untested) | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for case in report["cases"]:
        notes = [f"source only: {text}" for text in case["source_only"]]
        notes += [f"contextual only: {text}" for text in case["contextual_only"]]
        if not case["attachment_warnings_scored"]:
            notes.append("attachment warnings not scored")
        out.append(
            f"| {case['directory']} | {case['classification']} | {case['material_lines']} | "
            f"{listed(case['reference_warnings'])} | {listed(case['application_warnings'])} | "
            f"{'; '.join(notes) or '—'} |"
        )
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    files, report = run()
    if "--check" in argv:
        stale = [p for p, data in files.items() if not p.exists() or p.read_bytes() != data]
        expected = set(files) | {folder(c) / "input.eml" for c in canonical()["cases"]}
        extra = [p for p in (DIRECTORY / "cases").rglob("*") if p.is_file() and p not in expected]
        for path in stale + extra:
            print(f"stale: {path}")
        return 1 if stale or extra else 0
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
