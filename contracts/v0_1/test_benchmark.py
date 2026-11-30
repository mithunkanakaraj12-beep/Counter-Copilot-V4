"""Consistency between the approved matrix, the canonical benchmark and the fixtures, and
deterministic reference-parser checks on all 30 cases. No model is run or scored here."""

from __future__ import annotations

import copy
import hashlib
import json
import re

import pytest
from jsonschema import Draft202012Validator

import build_benchmark
import models as m
from conftest import HERE
from reference import email_derivation, grounding

DIRECTORY = HERE / "benchmark"
BENCHMARK = build_benchmark.canonical()
CASES = BENCHMARK["cases"]
BY_ID = {c["id"]: c for c in CASES}
IDS = [f"TC-{int(c['id']):03d}" for c in CASES]
EXTRACTION = json.loads((HERE / "extraction-proposal.schema.json").read_text(encoding="utf-8"))
APPROVED = DIRECTORY / "approved-matrix-revision-4.txt"
SUPERSEDED = DIRECTORY / "gemini_labels.json"

# Digests of inputs that must not change. A new approved revision gets new values here.
APPROVED_SHA256 = "b4bc20ec2f9538cfb3f6ac750a51e8ee62a26c3ef1714fb22af782c2173be1d5"
SUPERSEDED_SHA256 = "8b94705924d7239355b7c64bb35ac7ba3fd61e21d731604cd75359e38189730b"
# SHA-256 over "TC-nnn <sha256 of input.eml>\n" for the 30 cases.
EMAILS_SHA256 = "dc0e50580d144d1e895a96b49bcb3f8a21eddd39e24937c0c19fd12b7f4b335c"

FIELD_LABELS = {
    "Qty": "quantity",
    "Unit": "unit",
    "Dimensions": "dimensions",
    "Product": "product",
    "Species": "species",
    "Grade": "grade",
    "Treatment": "treatment",
}
FIELD_ROW = re.compile(
    r"^(Qty|Unit|Dimensions|Product|Species|Grade|Treatment): state=(\w+), value=(.*?)"
    r"(?:, ambiguity_reason=(\w+), candidates=(\[.*?\]))?(?: \[Evidence: (.*)\])?$"
)
QUOTE = re.compile(
    r'"([^"]*)" \(source=(\w+), occurrence=(\d+), role=(\w+); '
    r"reference start=(\d+), end=(\d+)\)"
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Reading the approved matrix, independently of the canonical JSON ----------------------


def matrix_evidence(text: str) -> list[dict]:
    found = list(QUOTE.finditer(text))
    assert ", ".join(match.group(0) for match in found) == text, text
    return [
        {
            "source": source,
            "quote": quote,
            "occurrence": int(occurrence),
            "role": role,
            "reference": {"start": int(start), "end": int(end)},
        }
        for quote, source, occurrence, role, start, end in (match.groups() for match in found)
    ]


def codes(text: str) -> list[str]:
    return [] if text == "None" else text.split(", ")


def read_matrix() -> dict[str, dict]:
    """Every line of every case must be understood; anything else fails."""
    body = APPROVED.read_text(encoding="utf-8").split("\nEND OF CASES\n")[0]
    cases: dict[str, dict] = {}
    case = line = source = None
    for row in filter(None, (r.strip() for r in body.splitlines())):
        if re.fullmatch(r"TC-\d{3}", row):
            case = cases[str(int(row[3:]))] = {
                "lines": [],
                "application_warnings": [],
                "attachment_warnings_scored": True,
                "source_only": [],
                "contextual_only": [],
            }
            line = source = None
        elif case is None:
            continue
        elif match := re.fullmatch(r'Original Wording: "(.*)"', row):
            case["email_text"] = match[1]
        elif row.startswith("Expected Classification: "):
            case["classification"] = row.split(": ", 1)[1]
        elif row in ("Expected Lines & States:", "Expected Lines & States: [Empty material list]"):
            line = None
        elif re.fullmatch(r"Line \d+:", row):
            line = None
        elif row.startswith("Line source: "):
            source, line = matrix_evidence(row.removeprefix("Line source: ")), None
        elif row.startswith(("Warnings: ", "Reference-parser warnings: ")):
            case["reference_warnings"] = codes(row.split(": ", 1)[1])
        elif row.startswith("Application warnings (expected, untested"):
            case["application_warnings"] = codes(row.rsplit(": ", 1)[1])
        elif row == "Attachment warnings: not scored":
            case["attachment_warnings_scored"] = False
        elif match := re.match(r'Source-only: "([^"]+)"', row):
            case["source_only"].append(match[1])
        elif match := re.match(r'Contextual only: "([^"]+)"', row):
            case["contextual_only"].append(match[1])
        else:
            match = FIELD_ROW.match(row)
            assert match, row
            label, state, value, reason, candidates, evidence = match.groups()
            if line is None:
                line = {"source_evidence": source}
                case["lines"].append(line)
                source = None
            assert FIELD_LABELS[label] not in line, row
            line[FIELD_LABELS[label]] = {
                "state": state,
                "value": None if value == "null" else value,
                "ambiguity_reason": reason,
                "candidates": json.loads(candidates) if candidates else [],
                "evidence": matrix_evidence(evidence) if evidence else [],
            }
    return cases


MATRIX = read_matrix()

CASE_KEYS = (
    "email_text",
    "classification",
    "reference_warnings",
    "application_warnings",
    "attachment_warnings_scored",
    "source_only",
    "contextual_only",
)


def case_differences(expected: dict, actual: dict) -> list[str]:
    """Exact comparison of two cases, including quote order, roles and offsets."""
    out = [key for key in CASE_KEYS if expected[key] != actual[key]]
    if len(expected["lines"]) != len(actual["lines"]):
        out.append("line count")
    for number, (a, b) in enumerate(zip(expected["lines"], actual["lines"]), 1):
        for key in ("source_evidence", *m.LINE_FIELDS):
            if a[key] != b[key]:
                out.append(f"line {number} {key}")
    return out


def without_reference(items: list[dict]) -> list[dict]:
    return [{k: v for k, v in item.items() if k != "reference"} for item in items]


def read_fixture(case: dict, name: str):
    return json.loads((build_benchmark.folder(case) / name).read_text(encoding="utf-8"))


def reference_result(case: dict, data: dict | None = None) -> m.GroundedProposal:
    raw = (build_benchmark.folder(case) / "input.eml").read_bytes()
    return build_benchmark.ground(case, raw, data or build_benchmark.proposal(case))


def field_results(grounded: m.GroundedProposal) -> list[tuple]:
    """What grounding decides about each field, leaving the evidence aside."""
    return [
        (name, r.state, build_benchmark.plain(r.value), r.ambiguity_reason, r.candidates)
        for line in grounded.lines
        for name in m.LINE_FIELDS
        for r in [getattr(line, name)]
    ]


def evidence_items():
    """(case, line index, field or 'source_evidence', item) for every quote."""
    for case in CASES:
        for index, line in enumerate(case["lines"]):
            for key in ("source_evidence", *m.LINE_FIELDS):
                items = line[key] if key == "source_evidence" else line[key]["evidence"]
                for item in items:
                    yield case, index, key, item


# Preserved inputs ----------------------------------------------------------------------


def test_the_30_cases_and_their_files_are_present():
    assert [c["id"] for c in CASES] == [str(n) for n in range(1, 31)]
    assert sorted(MATRIX, key=int) == [c["id"] for c in CASES]
    folders = sorted((DIRECTORY / "cases").iterdir())
    assert [p.name for p in folders] == IDS
    for path in folders:
        assert sorted(p.name for p in path.iterdir()) == [
            "input.eml",
            "label.proposal.json",
            "reference.grounded.json",
        ]


def test_approved_matrix_is_unchanged_and_recorded():
    assert sha256(APPROVED.read_bytes()) == APPROVED_SHA256
    approval = BENCHMARK["approval"]
    assert approval["approved_document"] == APPROVED.name
    assert approval["approved_document_sha256"] == APPROVED_SHA256
    assert (BENCHMARK["revision"], BENCHMARK["status"]) == (4, "approved")


def test_original_labels_are_preserved_and_marked_superseded():
    assert sha256(SUPERSEDED.read_bytes()) == SUPERSEDED_SHA256
    assert BENCHMARK["supersedes"] == {
        "file": SUPERSEDED.name,
        "sha256": SUPERSEDED_SHA256,
        "kept_as": "historical evidence",
    }
    readme = (DIRECTORY / "README.md").read_text(encoding="utf-8")
    assert re.search(r"gemini_labels\.json`[^\n]*superseded", readme)


def test_input_emails_are_unchanged():
    listing = "".join(
        f"{name} {sha256((DIRECTORY / 'cases' / name / 'input.eml').read_bytes())}\n"
        for name in IDS
    )
    assert sha256(listing.encode("utf-8")) == EMAILS_SHA256


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_email_wording_is_preserved_exactly(case):
    original = {c["id"]: c for c in json.loads(SUPERSEDED.read_text(encoding="utf-8"))["cases"]}
    raw = (build_benchmark.folder(case) / "input.eml").read_bytes()
    assert email_derivation.derive_email(raw).body_text == case["email_text"]
    assert case["email_text"] == original[case["id"]]["email_text"]
    assert case["category"] == original[case["id"]]["category"]


# Consistency ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_canonical_case_matches_the_approved_matrix(case):
    assert case_differences(MATRIX[case["id"]], case) == []
    for line in case["lines"]:
        assert set(line) == {"source_evidence", *m.LINE_FIELDS}


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_proposal_fixture_matches_the_canonical_case(case):
    data = read_fixture(case, "label.proposal.json")
    assert Draft202012Validator(EXTRACTION).is_valid(data)
    m.ExtractionProposal.model_validate_json(json.dumps(data))
    assert data["classification"] == case["classification"]
    assert len(data["lines"]) == len(case["lines"])
    for fixture, line in zip(data["lines"], case["lines"]):
        assert fixture["source_evidence"] == without_reference(line["source_evidence"])
        for name in m.LINE_FIELDS:
            label = dict(line[name])
            label["evidence"] = without_reference(label["evidence"])
            assert fixture[name] == label, name
    assert {record["state"] for record in data["job_details"].values()} == {"missing"}
    assert data["multiple_jobs_evidence"] == []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_grounded_fixture_matches_the_canonical_case(case):
    text = (build_benchmark.folder(case) / "reference.grounded.json").read_text(encoding="utf-8")
    grounded = m.GroundedProposal.model_validate_json(text)
    assert build_benchmark.differences(case, grounded) == []


def test_generated_files_are_current():
    assert build_benchmark.main(["--check"]) == 0


MUTATIONS = {
    "classification": ("11", lambda c: c.update(classification="follow_up")),
    "wording": ("11", lambda c: c.update(email_text=c["email_text"] + " ")),
    "value": ("18", lambda c: c["lines"][0]["dimensions"].update(value="20 ft")),
    "state": ("3", lambda c: c["lines"][0]["product"].update(state="ambiguous")),
    "reason": ("18", lambda c: c["lines"][0]["unit"].update(ambiguity_reason="unreadable")),
    "evidence text": ("5", lambda c: c["lines"][0]["product"]["evidence"][0].update(quote="trin")),
    "evidence source": ("5", lambda c: c["lines"][0]["product"]["evidence"][0].update(source="subject")),
    "occurrence": ("21", lambda c: c["lines"][2]["quantity"]["evidence"][0].update(occurrence=0)),
    "role": ("13", lambda c: c["lines"][0]["dimensions"]["evidence"][0].update(role="supports")),
    "offset": ("21", lambda c: c["lines"][2]["quantity"]["evidence"][0]["reference"].update(start=8)),
    "line source": ("24", lambda c: c["lines"][0]["source_evidence"][0].update(quote=c["email_text"])),
    "candidates": ("11", lambda c: c["lines"][0]["quantity"].update(candidates=["60"])),
    "added candidate": ("13", lambda c: c["lines"][0]["dimensions"].update(candidates=["2x6x16"])),
    "removed line": ("21", lambda c: c["lines"].pop()),
    "reference warning": ("11", lambda c: c.update(reference_warnings=[])),
    "application warning": ("27", lambda c: c.update(application_warnings=[])),
    "attachment scoring": ("29", lambda c: c.update(attachment_warnings_scored=True)),
    "contextual note": ("24", lambda c: c.update(contextual_only=[])),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_any_divergence_from_the_matrix_is_detected(name):
    number, mutate = MUTATIONS[name]
    case = copy.deepcopy(BY_ID[number])
    mutate(case)
    assert case != BY_ID[number], "the mutation must change something"
    assert case_differences(MATRIX[number], case) != []


# Evidence roles ------------------------------------------------------------------------


def test_every_quote_states_its_role():
    items = list(evidence_items())
    assert all(set(i) == {"source", "quote", "occurrence", "role", "reference"} for *_, i in items)
    assert sum(key != "source_evidence" for _, _, key, _ in items) == 106
    assert sum(key == "source_evidence" for _, _, key, _ in items) == 32
    conflicts = [(c["id"], key, i["quote"]) for c, _, key, i in items if i["role"] == "conflicts"]
    assert conflicts == [
        ("11", "quantity", "50"),
        ("12", "quantity", "10"),
        ("13", "dimensions", "2x6x12s"),
    ]
    assert {i["role"] for *_, i in items} == {"supports", "conflicts"}


@pytest.mark.parametrize(
    "number, field, roles",
    [
        ("11", "quantity", {"60": "supports", "50": "conflicts"}),
        ("12", "quantity", {"twenty": "supports", "10": "conflicts"}),
        ("13", "dimensions", {"16 footers": "supports", "2x6x12s": "conflicts"}),
    ],
)
def test_roles_are_stored_not_inferred_from_quote_order(number, field, roles):
    case = copy.deepcopy(BY_ID[number])
    for order in (1, -1):
        case["lines"][0][field]["evidence"] = BY_ID[number]["lines"][0][field]["evidence"][::order]
        built = build_benchmark.proposal(case)["lines"][0][field]["evidence"]
        assert {e["quote"]: e["role"] for e in built} == roles


def test_a_quote_without_a_role_cannot_be_built():
    case = copy.deepcopy(BY_ID["11"])
    del case["lines"][0]["quantity"]["evidence"][0]["role"]
    with pytest.raises(KeyError, match="role"):
        build_benchmark.proposal(case)


@pytest.mark.parametrize("number, field", [("11", "quantity"), ("12", "quantity"), ("13", "dimensions")])
def test_swapped_roles_are_only_caught_by_comparing_roles(number, field):
    """Reference grounding decides the same field result either way, so roles are compared."""
    case = copy.deepcopy(BY_ID[number])
    for item in case["lines"][0][field]["evidence"]:
        item["role"] = {"supports": "conflicts", "conflicts": "supports"}[item["role"]]
    swapped = reference_result(case)
    assert field_results(swapped) == field_results(reference_result(BY_ID[number]))
    assert build_benchmark.differences(BY_ID[number], swapped) == [f"line 1 {field}"]
    assert case_differences(MATRIX[number], case) == [f"line 1 {field}"]


def test_single_quote_ambiguous_fields_are_supports():
    found = [
        (case["id"], name, line[name]["evidence"][0]["role"])
        for case in CASES
        for line in case["lines"]
        for name in m.LINE_FIELDS
        if line[name]["state"] == "ambiguous" and len(line[name]["evidence"]) == 1
    ]
    assert found == [
        (number, field, "supports")
        for number, field in (
            ("3", "unit"),
            ("6", "quantity"),
            ("9", "quantity"),
            ("9", "unit"),
            ("14", "unit"),
            ("16", "quantity"),
            ("16", "unit"),
            ("18", "unit"),
            ("19", "dimensions"),
            ("20", "dimensions"),
            ("27", "quantity"),
            ("30", "quantity"),
        )
    ]


# Deterministic reference-parser behaviour ----------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_reference_rules_reproduce_the_case(case):
    assert build_benchmark.differences(case, reference_result(case)) == []


def occurrences(text: str, quote: str) -> list[int]:
    """Start offsets, counting overlapping matches."""
    return [match.start() for match in re.finditer(f"(?={re.escape(quote)})", text)]


def test_reference_offsets_follow_from_source_and_occurrence():
    for case, index, key, item in evidence_items():
        text, quote = case["email_text"], item["quote"]
        start, end = item["reference"]["start"], item["reference"]["end"]
        assert item["source"] == "body_text"
        assert text[start:end] == quote
        assert occurrences(text, quote)[item["occurrence"]] == start, (case["id"], key, quote)
        # A quote never starts or ends inside a longer word or number.
        assert start == 0 or not text[start - 1].isalnum(), (case["id"], key, quote)
        assert end == len(text) or not text[end].isalnum(), (case["id"], key, quote)
        line = case["lines"][index]["source_evidence"][0]["reference"]
        assert line["start"] <= start and end <= line["end"], (case["id"], key, quote)


@pytest.mark.parametrize(
    "occurrence, state, span",
    [(0, "ambiguous", (8, 9)), (1, "ambiguous", (19, 20)), (2, "extracted", (43, 44))],
)
def test_occurrence_selects_the_quoted_position(occurrence, state, span):
    case = copy.deepcopy(BY_ID["21"])
    case["lines"][2]["quantity"]["evidence"][0]["occurrence"] = occurrence
    record = reference_result(case).lines[2].quantity
    assert record.state == state
    assert [(e.start, e.end) for e in record.evidence] == [span]


def test_a_missing_occurrence_rejects_the_run():
    case = copy.deepcopy(BY_ID["21"])
    case["lines"][2]["quantity"]["evidence"][0]["occurrence"] = 99
    with pytest.raises(grounding.StructuralRejection):
        reference_result(case)


def test_line_sources_do_not_overlap_and_multi_item_spans_are_kept():
    spans = {
        case["id"]: [
            (e["reference"]["start"], e["reference"]["end"])
            for line in case["lines"]
            for e in line["source_evidence"]
        ]
        for case in CASES
    }
    assert {n: spans[n] for n in ("21", "22", "23", "24", "25")} == {
        "21": [(5, 17), (19, 37), (43, 68)],
        "22": [(0, 17), (24, 45)],
        "23": [(5, 21), (26, 49)],
        "24": [(36, 61)],
        "25": [(0, 12), (17, 44)],
    }
    for case in CASES:
        if case["id"] in ("21", "22", "23", "24", "25"):
            ordered = spans[case["id"]]
            assert all(a[1] <= b[0] for a, b in zip(ordered, ordered[1:]))
        else:
            assert all(s == (0, len(case["email_text"])) for s in spans[case["id"]])


# Approved decisions --------------------------------------------------------------------


def test_scoring_policy_is_recorded_without_a_scorer():
    assert BENCHMARK["model_evaluation"] == {"performed": False, "scorer_implemented": False}
    policy = BENCHMARK["scoring_policy"]
    assert policy["evidence_compared_on"] == ["source", "quote", "occurrence", "role"]
    assert policy["evidence_role_match"] == "exact"
    assert "one-to-one" in policy["line_matching"]
    assert "material-line recall" in policy["line_source_evidence"]
    assert policy["not_scored"] == [
        "server-computed start and end offsets",
        "predicted line order",
        "evidence quote order",
        "candidate order",
        "job details",
        "application warnings",
    ]
    assert policy["accuracy_thresholds"]["status"] == "open"
    assert policy["accuracy_thresholds"]["decision"] == "U-22"
    assert "not a resolved value" in policy["supports_on_ambiguous_field"]


def test_line_recall_denominator_excludes_framing_pkg():
    lines = [(case, line) for case in CASES for line in case["lines"]]
    assert len(lines) == BENCHMARK["scoring_policy"]["material_line_recall_denominator"] == 32
    assert BY_ID["24"]["contextual_only"] == ["framing pkg"]
    assert len(BY_ID["24"]["lines"]) == 1
    assert "framing" not in json.dumps(BY_ID["24"]["lines"])


def test_case_specific_decisions():
    assert BY_ID["13"]["lines"][0]["dimensions"]["candidates"] == []
    assert BY_ID["3"]["lines"][0]["product"]["state"] == "missing"
    assert BY_ID["3"]["lines"][0]["unit"]["ambiguity_reason"] == "unrecognized_term"
    assert BY_ID["18"]["lines"][0]["grade"]["state"] == "missing"
    assert BY_ID["4"]["source_only"] == ["80lb"]
    assert "80lb" not in json.dumps(
        [BY_ID["4"]["lines"][0][name] for name in m.LINE_FIELDS]
    )


def test_attachment_warnings_are_not_scored_for_cases_24_and_29():
    unscored = [c["id"] for c in CASES if not c["attachment_warnings_scored"]]
    assert unscored == BENCHMARK["scoring_policy"]["attachment_warnings_not_scored"] == ["24", "29"]
    assert all("unprocessed_attachment" not in c["reference_warnings"] for c in CASES)


def test_application_warnings_stay_separate():
    found = {c["id"]: c["application_warnings"] for c in CASES if c["application_warnings"]}
    assert found == {
        "27": ["possible_follow_up"],
        "28": ["uncertain_classification"],
        "29": ["uncertain_classification"],
    }
    for number, warnings in found.items():
        assert all(m.WarningCode(code) for code in warnings)
        grounded = read_fixture(BY_ID[number], "reference.grounded.json")
        assert not {w["code"] for w in grounded["warnings"]} & set(warnings)
        assert "application_warnings" not in read_fixture(BY_ID[number], "label.proposal.json")


def test_report_states_the_result_and_claims_no_evaluation():
    report = json.loads((DIRECTORY / "compatibility.json").read_text(encoding="utf-8"))
    summary = report["summary"]
    assert (summary["cases"], summary["cases_reproduced_by_reference_rules"]) == (30, 30)
    assert (summary["material_lines"], summary["field_quotes"]) == (32, 106)
    assert summary["model_evaluation_performed"] is False
    text = build_benchmark.REPORT.read_text(encoding="utf-8")
    assert "No AI model has been evaluated" in text
