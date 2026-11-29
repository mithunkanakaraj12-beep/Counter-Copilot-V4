"""D-018: what an unresolved conflicting redelivery blocks, keeps visible and never records.

These check contract shapes and one reference rule. Refusing the approval or mark-handled
call, and keeping items in a stored view, need an application.
"""

from __future__ import annotations

import itertools
import re

import pytest

import models as m
from reference import inbox
from test_contract import (
    OPERATIONS,
    PERSON,
    UUID_A,
    example,
    model_valid,
    non_request,
    schema_valid,
)

CONFLICT = "conflicting_redelivery"
BLOCKER = "unresolved_conflicting_redelivery"
REQUEST_TARGET = {"scope": "request", "line_id": None, "field": None}


def accepted(component: str, data) -> None:
    assert model_valid(component, data)
    assert schema_valid(component, data)


def rejected(component: str, data) -> None:
    assert not model_valid(component, data)
    assert not schema_valid(component, data)


def conflicted() -> dict:
    return example("request-detail.conflict.json")


def conflict_warning() -> dict:
    return next(w for w in conflicted()["warnings"] if w["code"] == CONFLICT)


def conflict_blocker(**changes) -> dict:
    return {**conflicted()["approval_blockers"][0], **changes}


def in_state(state: str) -> dict:
    """A request in each review state that also carries the conflict warning and blocker."""
    if state == "draft_ready":
        return conflicted()
    data = example("request-detail.approved.json")
    data["warnings"].append(conflict_warning())
    data["approval_blockers"] = [conflict_blocker()]
    if state == "declined":
        data.update(review_state="declined", approval=None)
    return data


STATES = [state.value for state in m.ReviewState]


# --- Rule 1: an unresolved conflict blocks internal approval ----------------------


def test_the_conflicted_draft_is_otherwise_ready_to_approve():
    data = conflicted()
    accepted("RequestDetail", data)
    assert data["review_state"] == "draft_ready" and data["approval"] is None
    assert data["content"] == example("request-detail.approved.json")["content"]
    assert [b["code"] for b in data["approval_blockers"]] == [BLOCKER]


@pytest.mark.parametrize("state", STATES)
def test_the_conflict_blocker_is_listed_in_every_review_state(state):
    accepted("RequestDetail", in_state(state))
    rejected("RequestDetail", {**in_state(state), "approval_blockers": []})


def test_a_conflict_after_approval_is_shown_and_does_not_revoke_it():
    """Existing behaviour (contract section 12), kept and flagged for the owner."""
    data = in_state("internally_approved")
    assert data["approval"]["status"] == "active"
    assert data["approval"] == example("request-detail.approved.json")["approval"]
    accepted("RequestDetail", data)


def test_the_blocker_needs_the_conflict_warning():
    data = conflicted()
    data["warnings"] = [w for w in data["warnings"] if w["code"] != CONFLICT]
    rejected("RequestDetail", data)
    data["approval_blockers"] = []
    accepted("RequestDetail", data)


def test_several_conflict_warnings_are_one_blocker():
    data = conflicted()
    data["warnings"].append({**conflict_warning(), "warning_id": "w-second"})
    accepted("RequestDetail", data)
    data["approval_blockers"].append(conflict_blocker(blocker_id="second"))
    rejected("RequestDetail", data)


@pytest.mark.parametrize(
    "changes",
    [
        {"target": {"scope": "line", "line_id": UUID_A, "field": None}},
        {"target": {"scope": "job_detail", "line_id": None, "field": "notes"}},
        {"warning_id": "w-1"},
    ],
    ids=["line", "job-detail", "warning-id"],
)
def test_the_blocker_targets_the_request_and_names_no_warning(changes):
    accepted("ApprovalBlocker", conflict_blocker())
    rejected("ApprovalBlocker", conflict_blocker(**changes))


def test_the_conflict_is_a_separate_issue_from_having_no_lines():
    data = conflicted()
    data["content"]["lines"] = []
    data["approval_blockers"].append(
        {
            "blocker_id": "no-lines",
            "code": "no_active_lines",
            "message": "Add a line.",
            "target": REQUEST_TARGET,
            "warning_id": None,
        }
    )
    accepted("RequestDetail", data)


def test_a_conflict_is_never_reported_as_an_unacknowledged_warning():
    data = conflicted()
    data["approval_blockers"].append(
        {
            "blocker_id": "ack",
            "code": "warning_not_acknowledged",
            "message": "Acknowledge.",
            "target": REQUEST_TARGET,
            "warning_id": conflict_warning()["warning_id"],
        }
    )
    assert not model_valid("RequestDetail", data)  # a cross-field rule, models only


def test_no_operation_resolves_a_conflict():
    names = [f"{path} {op['operationId']}" for path, _, op in OPERATIONS]
    assert len(names) == 15
    assert not [n for n in names if re.search("resol|conflict|quarantin", n, re.IGNORECASE)]


# --- Rule 2: a conflicted communication stays open to view ------------------------


def conflicted_non_request(handled: bool, allowed: bool) -> dict:
    data = non_request(handled, has_conflicting_redelivery=True)
    data["status"]["handling"]["mark_handled_allowed"] = allowed
    return data


def test_a_conflicted_non_request_cannot_be_marked_handled():
    accepted("CommunicationDetail", non_request(False))  # allowed without a conflict
    accepted("CommunicationDetail", conflicted_non_request(False, allowed=False))
    rejected("CommunicationDetail", conflicted_non_request(False, allowed=True))


def test_handling_recorded_before_the_conflict_is_kept():
    """No automatic reopen is defined. The item returns to the default view instead."""
    accepted("CommunicationDetail", conflicted_non_request(True, allowed=False))
    rejected("CommunicationDetail", conflicted_non_request(True, allowed=True))


def inbox_item(*, allowed=False, blockers=None, attention=(CONFLICT,)) -> dict:
    summary = None
    if blockers is not None:
        summary = {
            "request_id": UUID_A,
            "review_state": "draft_ready",
            "version": 1,
            "active_line_count": 1,
            "blocker_count": blockers,
            "ambiguous_field_count": 0,
            "missing_field_count": 0,
            "unselected_line_count": 0,
        }
    handling = non_request(False)["status"]["handling"]
    return {
        "communication_id": UUID_A,
        "channel": "email",
        "received_at": "2026-11-25T15:00:00Z",
        "ingested_at": "2026-11-25T15:00:05Z",
        "updated_at": "2026-11-25T15:00:05Z",
        "sender": None,
        "subject": None,
        "preview": None,
        "processing_state": "completed",
        "classification": "non_request",
        "failure_code": None,
        "attachment_count": 0,
        "warning_codes": list(attention),
        "attention": list(attention),
        "handling": {**handling, "mark_handled_allowed": allowed, "changed_by": None},
        "related_messages": [],
        "request": summary,
    }


def test_inbox_items_with_a_conflict():
    accepted("InboxItem", inbox_item())
    accepted("InboxItem", inbox_item(blockers=1))
    rejected("InboxItem", inbox_item(allowed=True))
    rejected("InboxItem", inbox_item(blockers=0))
    accepted("InboxItem", inbox_item(allowed=True, attention=()))
    accepted("InboxItem", inbox_item(blockers=0, attention=()))


OTHER_FLAGS = [f for f in m.AttentionFlag if f != m.AttentionFlag.CONFLICTING_REDELIVERY]


@pytest.mark.parametrize(
    "handling, state, extra",
    list(
        itertools.product(
            ("open", "handled"), (None, *m.ReviewState), ((), (OTHER_FLAGS[0],))
        )
    ),
)
def test_a_conflict_never_leaves_the_default_view(handling, state, extra):
    flags = [m.AttentionFlag.CONFLICTING_REDELIVERY, *extra]
    assert inbox.needs_review(handling, state, flags)


@pytest.mark.parametrize(
    "handling, state, flags, expected",
    [
        ("open", None, [], True),
        ("open", m.ReviewState.DRAFT_READY, [], True),
        ("open", m.ReviewState.INTERNALLY_APPROVED, [], False),
        ("open", m.ReviewState.DECLINED, [], False),
        ("open", m.ReviewState.INTERNALLY_APPROVED, OTHER_FLAGS[:1], True),
        ("handled", None, [], False),
        ("handled", None, OTHER_FLAGS, False),
    ],
)
def test_the_default_view_without_a_conflict_is_unchanged(handling, state, flags, expected):
    assert inbox.needs_review(handling, state, flags) is expected


# --- Rule 3: a conflict is never recorded as acknowledged -------------------------


def acknowledged(code: str) -> dict:
    record = example("request-detail.approved.json")["approval"]["acknowledged_warnings"][1]
    return {**record, "code": code}


@pytest.mark.parametrize("code", [c.value for c in m.WarningCode])
def test_only_a_conflict_is_barred_from_acknowledged_warnings(code):
    check = rejected if code == CONFLICT else accepted
    check("AcknowledgedWarning", acknowledged(code))


@pytest.mark.parametrize("state", ["active", "revoked"])
def test_an_approval_record_cannot_list_a_conflict(state):
    data = example("request-detail.approved.json")["approval"]
    if state == "revoked":
        data.update(
            status="revoked",
            revoked_by=PERSON,
            revoked_at="2026-11-25T17:00:00Z",
            revocation_reason="Reopened.",
        )
    accepted("ApprovalRecord", data)
    warning = conflict_warning()
    data["acknowledged_warnings"].append(
        {
            **{k: warning[k] for k in ("warning_id", "code", "message", "target")},
            "marked_false_positive": False,
        }
    )
    rejected("ApprovalRecord", data)


def test_a_possible_duplicate_is_still_acknowledged():
    assert m.WarningCode.POSSIBLE_DUPLICATE not in m.NO_ACKNOWLEDGMENT_WARNINGS
    accepted("AcknowledgedWarning", acknowledged("possible_duplicate"))
