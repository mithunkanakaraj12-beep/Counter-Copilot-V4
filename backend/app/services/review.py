"""Warnings and approval blockers, computed on read from current facts (section 10).

Phase 1 has no edit operation, so no line can carry a SKU selection or be removed. The
warnings and blockers that depend on those are not written yet, and ``blockers`` refuses a
selected line instead of silently omitting its checks.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from app.core.contract import models as m


@dataclass(frozen=True)
class MessageFacts:
    """What is currently true about a request's originating communication."""

    classification: m.Classification
    has_attachments: bool
    attachment_digests: tuple[str, ...]
    possible_duplicate_of: tuple[str, ...]
    conflict_ids: tuple[str, ...]  # quarantined conflicting deliveries; empty if none
    earlier: tuple[str, ...]  # reliably linked
    newer: tuple[str, ...]
    same_sender_unlinked: bool


MESSAGES = {
    "unprocessed_attachment": "Attachments were not read. Open the original message.",
    "possible_duplicate": "This message may repeat another one.",
    "conflicting_redelivery": "A later delivery of this message had different content. "
    "It is quarantined.",
    "possible_follow_up": "These lines may follow up on an earlier request.",
    "newer_related_message": "A newer message is linked to this request.",
    "possible_follow_up_same_sender": "The same sender wrote within the previous seven days.",
    "uncertain_classification": "It is unclear whether this is a material request.",
    "possible_correction_language": "Wording may correct an earlier statement.",
    "uncited_quantity_text": "A number in the message is not linked to any line.",
    "evidence_in_quoted_text": "Evidence comes from quoted or forwarded text.",
    "overlapping_line_evidence": "Two lines rely on the same wording.",
    "multiple_jobs_detected": "The message may cover more than one job.",
    "html_derived_text": "The text was derived from HTML and may include hidden content.",
}

_REQUEST = {"scope": "request", "line_id": None, "field": None}


def _warning(request_id, code: str, target=_REQUEST, evidence=(), related=(), state=()):
    """The ID changes whenever the condition does."""
    condition = [
        str(request_id),
        code,
        target,
        [[e.source, e.start, e.end] for e in evidence],
        sorted(related),
        sorted(state),
    ]
    digest = hashlib.sha256(json.dumps(condition, sort_keys=True).encode()).hexdigest()
    return m.ReviewWarning.model_validate_json(
        json.dumps(
            {
                "warning_id": f"w-{digest[:24]}",
                "code": code,
                "message": MESSAGES[code],
                "target": target,
                "requires_acknowledgement": code not in m.NO_ACKNOWLEDGMENT_WARNINGS,
                "heuristic": code in m.HEURISTIC_WARNINGS,
                "evidence": [e.model_dump(mode="json") for e in evidence],
                "related_communication_ids": sorted(related),
            }
        )
    )


def warnings(
    request_id: str,
    content: m.RequestContent,
    grounded: m.GroundedProposal,
    facts: MessageFacts,
) -> list[m.ReviewWarning]:
    found: list[m.ReviewWarning] = []
    line_ids = {line.position: str(line.line_id) for line in content.lines}

    def add(code: str, **kwargs) -> None:
        found.append(_warning(request_id, code, **kwargs))

    if facts.conflict_ids:
        add("conflicting_redelivery", state=facts.conflict_ids)
    if facts.has_attachments:
        add("unprocessed_attachment", state=facts.attachment_digests)
    if facts.possible_duplicate_of:
        add("possible_duplicate", related=facts.possible_duplicate_of)
    has_model_lines = any(line.origin == "model" for line in content.lines)
    if has_model_lines and (
        facts.classification == m.Classification.FOLLOW_UP or facts.earlier
    ):
        add("possible_follow_up", related=facts.earlier)
    if facts.newer:
        add("newer_related_message", related=facts.newer)
    if facts.same_sender_unlinked:
        add("possible_follow_up_same_sender")
    if facts.classification == m.Classification.UNCERTAIN:
        add("uncertain_classification")
    for item in grounded.warnings:
        # Model lines keep their position, which is the grounded line index plus one.
        target = (
            _REQUEST
            if item.line_index is None
            else {"scope": "line", "line_id": line_ids[item.line_index + 1], "field": None}
        )
        add(item.code.value, target=target, evidence=item.evidence)
    return found


def _blocker(code: str, message: str, scope="request", line_id=None, field=None):
    return m.ApprovalBlocker.model_validate_json(
        json.dumps(
            {
                "blocker_id": f"{code}:{scope}:{line_id}:{field}",
                "code": code,
                "message": message,
                "target": {"scope": scope, "line_id": line_id, "field": field},
                "warning_id": None,
            }
        )
    )


def blockers(content: m.RequestContent, has_conflict: bool) -> list[m.ApprovalBlocker]:
    found: list[m.ApprovalBlocker] = []
    if has_conflict:
        found.append(
            _blocker(
                "unresolved_conflicting_redelivery",
                "Approval waits for the conflicting redelivery to be resolved.",
            )
        )
    active = [line for line in content.lines if line.status == "active"]
    if not active:
        found.append(_blocker("no_active_lines", "Add at least one line."))
    for line in active:
        line_id = str(line.line_id)

        def add(code: str, message: str, name: str) -> None:
            found.append(_blocker(code, message, "line", line_id, name))

        for name in m.LINE_FIELDS:
            value = getattr(line, name)
            if name in ("quantity", "unit"):
                if value.state not in m.RESOLVED_STATES:
                    add(f"{name}_unresolved", f"Decide the {name}.", name)
            elif value.state == "ambiguous":
                add("ambiguous_field", f"Decide the {name}.", name)
        if line.match.selection is not None:
            raise NotImplementedError("selected-SKU checks arrive with request editing")
        add("sku_not_selected", "Select a catalog item.", "sku")
    for name in m.JOB_FIELDS:
        if getattr(content.job_details, name).state == "ambiguous":
            found.append(
                _blocker(
                    "ambiguous_field",
                    f"Decide the {name.replace('_', ' ')}.",
                    "job_detail",
                    None,
                    name,
                )
            )
    return found
