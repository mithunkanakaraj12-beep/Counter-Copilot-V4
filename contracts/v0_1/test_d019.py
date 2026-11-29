"""D-019: the default inbox view, revision history and false-positive warning IDs.

These check contract shapes and pure reference rules. Selecting stored rows, storing
revisions and running the ID checks inside a transaction need an application.
"""

from __future__ import annotations

import itertools
import json

import pytest

import build_examples
import models as m
from reference import decisions, history, inbox
from test_conflicts import accepted, rejected
from test_contract import OPERATIONS, UUID_A, example, model_valid, schema_valid


def model_only_rejected(component: str, data) -> None:
    """A rule JSON Schema cannot express: the model refuses what the schema lets through."""
    assert not model_valid(component, data)
    assert schema_valid(component, data)


# --- B-1: the default inbox view ---------------------------------------------------

Flag = m.AttentionFlag
State = m.ReviewState
CONFLICT = Flag.CONFLICTING_REDELIVERY
OTHER_FLAGS = [flag for flag in Flag if flag != CONFLICT]
APPROVED, DECLINED, DRAFT = State.INTERNALLY_APPROVED, State.DECLINED, State.DRAFT_READY


@pytest.mark.parametrize(
    "handling, state, flags",
    [
        ("open", DRAFT, []),
        ("open", None, []),  # unhandled non-request, or follow-up without a draft
        ("open", None, [Flag.PROCESSING_FAILED]),
        ("open", DRAFT, [Flag.POSSIBLE_FOLLOW_UP]),
    ],
    ids=["open-request", "no-request", "failed", "follow-up-draft"],
)
def test_open_work_stays_in_the_view(handling, state, flags):
    assert inbox.needs_review(handling, state, flags)


@pytest.mark.parametrize(
    "handling, state", [("open", APPROVED), ("open", DECLINED), ("handled", None)]
)
@pytest.mark.parametrize("flags", [[], *[[flag] for flag in OTHER_FLAGS], OTHER_FLAGS])
def test_dispositioned_items_leave_whatever_other_flags_they_carry(handling, state, flags):
    assert not inbox.needs_review(handling, state, flags)


@pytest.mark.parametrize(
    "handling, state",
    [("open", APPROVED), ("open", DECLINED), ("handled", None), ("open", DRAFT), ("open", None)],
)
def test_a_conflict_overrides_every_disposition(handling, state):
    assert inbox.needs_review(handling, state, [CONFLICT])


ROWS = [
    inbox.InboxRow(handling, state, flags)
    for handling, state, flags in itertools.product(
        ("open", "handled"),
        (None, *State),
        ((), (CONFLICT,), (Flag.NEWER_RELATED_MESSAGE,)),
    )
]


def test_the_count_is_the_size_of_the_unfiltered_view():
    assert inbox.needs_review_count(ROWS) == len(inbox.select(ROWS))
    assert inbox.select(ROWS) == [row for row in ROWS if inbox.needs_review(*row)]
    assert 0 < inbox.needs_review_count(ROWS) < len(ROWS)


@pytest.mark.parametrize(
    "keep",
    [
        lambda row: row.handling_status == "handled",
        lambda row: row.review_state == DECLINED,
        lambda row: bool(row.attention),
        lambda row: not row.attention,
    ],
    ids=["handled", "declined", "with-flags", "without-flags"],
)
def test_filters_only_narrow_a_view(keep):
    for view in ("needs_review", "all"):
        narrowed = inbox.select(ROWS, view, [keep])
        assert narrowed == [row for row in inbox.select(ROWS, view) if keep(row)]
    hidden = [r for r in inbox.select(ROWS, "needs_review", [keep]) if r.review_state == DECLINED]
    assert all(CONFLICT in row.attention for row in hidden)


def test_view_all_still_lists_dispositioned_items():
    assert inbox.select(ROWS, "all") == ROWS
    with pytest.raises(ValueError):
        inbox.select(ROWS, "done")


def test_the_view_and_its_count_publish_the_same_rule():
    operations = {op["operationId"]: op for _, _, op in OPERATIONS}
    view = next(p for p in operations["listInbox"]["parameters"] if p.get("name") == "view")
    counts = operations["getInboxCounts"]
    rule = view["description"].split("needs_review: ")[1].split(". Other filters")[0]
    assert rule in counts["description"]
    assert not [p for p in counts.get("parameters", []) if p.get("in") == "query"]


# --- B-2: revision history ---------------------------------------------------------


def revisions() -> list[dict]:
    return example("revision-page.json")["items"]


def revision(version: int) -> dict:
    return json.loads(json.dumps(revisions()[version - 1]))


def full_history() -> list[dict]:
    outputs = build_examples.build()
    return build_examples.revision_history(
        outputs["request-detail.draft.json"],
        outputs["request-edit.json"],
        outputs["request-detail.approved.json"],
    )


def contents() -> list[m.RevisionContent]:
    return [
        m.RevisionContent.model_validate_json(json.dumps(item["content"]))
        for item in full_history()
    ]


def changed(version: int) -> list[tuple]:
    return [
        (
            change["target"]["field"],
            change["before"] and change["before"]["text"],
            change["after"] and change["after"]["text"],
        )
        for change in revision(version)["changes"]
    ]


def operations(version: int) -> list[str]:
    return [op["op"] for op in revision(version)["operations"]]


def test_the_examples_cover_each_kind_of_revision():
    assert [item["version"] for item in revisions()] == list(range(1, 10))
    assert changed(2) == [
        ("sku", None, "SYP-2X6-12-N2"),
        ("quantity", None, "24"),
        ("sku", None, "OSB-716"),
    ]
    assert changed(5) == [("species", "SYP", "SPF"), ("sku", "SYP-2X6-12-N2", None)]
    for version, op in ((6, "add_line"), (7, "remove_line"), (8, "restore_line")):
        assert operations(version) == [op] and changed(version) == []
    for version, action in ((3, "approve_internal"), (4, "reopen"), (9, "decline")):
        assert operations(version) == [] and changed(version) == []
        assert revision(version)["decision"]["action"] == action


@pytest.mark.parametrize("item", range(9))
def test_each_example_revision_passes_both_validators(item):
    accepted("RevisionDetail", full_history()[item])


def test_recorded_changes_are_the_difference_between_stored_versions():
    stored = contents()
    for version in range(2, 10):
        expected = [
            c.model_dump(mode="json")
            for c in history.field_changes(stored[version - 2], stored[version - 1])
        ]
        assert revision(version)["changes"] == expected, version


def test_added_removed_and_restored_lines_are_not_field_changes():
    stored = contents()
    without, added, removed, restored = stored[4], stored[5], stored[6], stored[7]
    assert len(added.lines) == len(without.lines) + 1
    assert removed.lines[2].status == "removed" and restored.lines[2].status == "active"
    for before, after in ((without, added), (added, removed), (removed, restored)):
        assert history.field_changes(before, after) == []


def test_history_sku_values_come_from_the_stored_selection():
    """The reference rules take no catalog, so a later catalog change cannot reach them."""
    stored = contents()
    selected = stored[1].lines[0].match.selection
    after = history.field_changes(stored[0], stored[1])[0].after
    assert (after.sku_id, after.text) == (selected.sku.sku_id, selected.sku.code)
    cleared = history.field_changes(stored[3], stored[4])[-1]
    assert cleared.after is None and cleared.before.text == "SYP-2X6-12-N2"


def test_a_revision_has_no_live_catalog_evaluation():
    data = example("revision-detail.sku-selection.json")
    accepted("RevisionDetail", data)
    live = example("request-detail.approved.json")["content"]["lines"][0]["match"]["selection"]
    assert "current" not in data["content"]["lines"][0]["match"]["selection"]
    data["content"]["lines"][0]["match"]["selection"]["current"] = live["current"]
    rejected("RevisionDetail", data)


def test_the_current_request_still_requires_the_live_evaluation():
    data = example("request-detail.approved.json")
    del data["content"]["lines"][0]["match"]["selection"]["current"]
    rejected("RequestDetail", data)


def test_the_approval_digest_covers_the_reviewed_revision():
    """Section 12: the live evaluation is excluded from content_sha256."""
    approved = example("request-detail.approved.json")
    reviewed = contents()[approved["approval"]["approved_version"] - 1]
    assert approved["approval"]["content_sha256"] == m.canonical_sha256(reviewed)
    live = m.RequestContent.model_validate_json(json.dumps(approved["content"]))
    assert history.snapshot(live) == reviewed
    assert approved["approval"]["content_sha256"] != m.canonical_sha256(live)


def put(version: int, **changes) -> dict:
    return {**revision(version), **changes}


def a_change() -> dict:
    return revision(5)["changes"][0]


@pytest.mark.parametrize(
    "version, changes",
    [
        (3, {"operations": [{"op": "restore_line", "line_id": UUID_A}]}),
        (3, {"changes": "a change"}),
        (3, {"decision": None}),
        (3, {"decision": "decline"}),
        (2, {"decision": "decline"}),
        (1, {"operations": "ops"}),
        (5, {"operations": []}),
        (6, {"changes": "a change"}),
    ],
    ids=[
        "decision-with-operations", "decision-with-changes", "decision-missing",
        "wrong-action", "edit-with-decision", "creation-with-operations",
        "edit-without-operations", "structural-edit-with-changes",
    ],
)
def test_invalid_revisions_fail_both_validators(version, changes):
    stand_ins = {
        "a change": [a_change()],
        "decline": revision(9)["decision"],
        "ops": revision(5)["operations"],
    }
    changes = {
        key: stand_ins.get(value, value) if isinstance(value, str) else value
        for key, value in changes.items()
    }
    accepted("RevisionSummary", revision(version))
    rejected("RevisionSummary", put(version, **changes))


def test_a_decision_names_the_version_it_produced():
    data = revision(3)
    data["decision"]["resulting_version"] = 4
    model_only_rejected("RevisionSummary", data)


def test_a_mixed_edit_records_only_its_field_change():
    data = revision(5)
    data["operations"] += revision(6)["operations"]
    accepted("RevisionSummary", data)


def test_every_change_comes_from_a_field_operation():
    data = revision(5)
    data["changes"][0]["target"]["line_id"] = revision(7)["operations"][0]["line_id"]
    model_only_rejected("RevisionSummary", data)


def test_one_change_per_target():
    data = revision(5)
    data["changes"].append(data["changes"][0])
    model_only_rejected("RevisionSummary", data)


def field_change(index: int = 0, **changes) -> dict:
    return {**revision(5)["changes"][index], **changes}


@pytest.mark.parametrize(
    "data",
    [
        field_change(target={"scope": "request", "line_id": None, "field": None}),
        field_change(target={**field_change()["target"], "field": None}),
        field_change(before=None),
        field_change(after={**field_change()["after"], "state": None}),
        field_change(after={**field_change()["after"], "sku_id": UUID_A}),
        field_change(1, before=None),
        field_change(1, before={**field_change(1)["before"], "sku_id": None}),
        field_change(1, before={**field_change(1)["before"], "state": "extracted"}),
        field_change(1, before={**field_change(1)["before"], "text": None}),
    ],
    ids=[
        "request-scope", "whole-line", "field-without-before", "field-without-state",
        "field-with-sku", "sku-nothing", "sku-without-id", "sku-with-state", "sku-without-code",
    ],
)
def test_invalid_changes_fail_both_validators(data):
    rejected("FieldChange", data)


@pytest.mark.parametrize(
    "edit",
    [
        {"text": "ANOTHER-CODE"},
        {"sku_id": UUID_A},
    ],
    ids=["code", "id"],
)
def test_a_sku_change_must_match_that_revisions_stored_selection(edit):
    data = example("revision-detail.sku-selection.json")
    data["summary"]["changes"][0]["after"].update(edit)
    model_only_rejected("RevisionDetail", data)


def test_a_change_names_a_line_of_its_revision():
    data = example("revision-detail.sku-selection.json")
    data["content"]["lines"] = data["content"]["lines"][1:]
    model_only_rejected("RevisionDetail", data)


# --- B-3: false-positive warning IDs ----------------------------------------------


def approve(acknowledged, false_positive=()) -> dict:
    return {
        "action": "approve_internal",
        "expected_version": 2,
        "acknowledged_warning_ids": list(acknowledged),
        "false_positive_warning_ids": list(false_positive),
    }


def decline(false_positive) -> dict:
    return {
        "action": "decline",
        "expected_version": 2,
        "reason": "Synthetic.",
        "false_positive_warning_ids": list(false_positive),
    }


def test_acknowledged_false_positives_are_accepted():
    accepted("DecisionRequest", approve(["a", "b"], ["a"]))
    accepted("DecisionRequest", approve([], []))
    accepted("DecisionRequest", decline(["a"]))


@pytest.mark.parametrize(
    "data",
    [
        approve(["a", "a"]),
        approve(["a"], ["a", "a"]),
        decline(["a", "a"]),
        approve([], ["a"]),
    ],
    ids=["twice-acknowledged", "twice-false", "twice-false-decline", "none-acknowledged"],
)
def test_malformed_id_lists_fail_both_validators(data):
    rejected("DecisionRequest", data)


def test_a_false_positive_must_be_acknowledged():
    """The general subset rule compares two arrays, which JSON Schema cannot do."""
    model_only_rejected("DecisionRequest", approve(["a"], ["b"]))


def record(**changes) -> dict:
    return {**revision(9)["decision"], **changes}


def test_stored_decisions_hold_unique_ids_and_reopen_holds_none():
    accepted("DecisionRecord", record())
    rejected("DecisionRecord", record(false_positive_warning_ids=["a", "a"]))
    rejected("DecisionRecord", record(action="reopen"))


def approval() -> dict:
    return example("request-detail.approved.json")["approval"]


def test_only_a_heuristic_can_be_recorded_as_false_positive():
    heuristic, other = approval()["acknowledged_warnings"][:2]
    accepted("AcknowledgedWarning", {**heuristic, "marked_false_positive": True})
    rejected("AcknowledgedWarning", {**other, "marked_false_positive": True})


def test_an_approval_lists_each_warning_once():
    data = approval()
    first = data["acknowledged_warnings"][0]
    data["acknowledged_warnings"].append(first)
    rejected("ApprovalRecord", data)
    data["acknowledged_warnings"][-1] = {**first, "message": "Different."}
    model_only_rejected("ApprovalRecord", data)


def marked_approval(marked: bool, decided: bool) -> dict:
    data = example("request-detail.approved.json")
    first = data["approval"]["acknowledged_warnings"][0]
    first["marked_false_positive"] = marked
    data["last_decision"]["false_positive_warning_ids"] = [first["warning_id"]] if decided else []
    return data


def test_the_approval_and_its_decision_name_the_same_false_positives():
    accepted("RequestDetail", marked_approval(True, True))
    model_only_rejected("RequestDetail", marked_approval(True, False))
    model_only_rejected("RequestDetail", marked_approval(False, True))


def current_warnings() -> list[m.ReviewWarning]:
    data = example("request-detail.approved.json")["warnings"]
    data = [*data, example("request-detail.conflict.json")["warnings"][-1]]
    informational = {
        **data[1],
        "warning_id": "w-info",
        "code": "html_derived_text",
        "requires_acknowledgement": False,
    }
    return [m.ReviewWarning.model_validate_json(json.dumps(w)) for w in [*data, informational]]


def ids(code: str) -> str:
    return next(w.warning_id for w in current_warnings() if w.code == code)


HEURISTIC = "possible_correction_language"
OTHER = "selected_sku_attribute_unverified"


def problems(data: dict) -> list[tuple[str, str]]:
    decision = m.DecisionRequest.model_validate_json(json.dumps(data)).root
    found = decisions.warning_id_errors(decision, current_warnings())
    return [(error.location, error.message) for error in found]


def test_current_eligible_ids_are_usable():
    assert problems(approve([ids(HEURISTIC), ids(OTHER)], [ids(HEURISTIC)])) == []
    assert problems(decline([ids(HEURISTIC)])) == []
    assert problems(approve([ids("html_derived_text")])) == []
    assert problems(example("decision.approve.json")) == []


def test_unknown_or_stale_ids_are_refused():
    stale = ids(HEURISTIC) + "-before-the-condition-changed"
    assert problems(approve([stale])) == [
        ("/acknowledged_warning_ids/0", decisions.NOT_CURRENT)
    ]
    assert problems(approve([ids(OTHER), stale], [stale])) == [
        ("/acknowledged_warning_ids/1", decisions.NOT_CURRENT),
        ("/false_positive_warning_ids/0", decisions.NOT_CURRENT),
    ]
    assert problems(decline(["w-unknown"])) == [
        ("/false_positive_warning_ids/0", decisions.NOT_CURRENT)
    ]


def test_ineligible_ids_are_refused():
    assert problems(approve([ids(OTHER)], [ids(OTHER)])) == [
        ("/false_positive_warning_ids/0", decisions.NOT_HEURISTIC)
    ]
    assert problems(decline([ids(OTHER)])) == [
        ("/false_positive_warning_ids/0", decisions.NOT_HEURISTIC)
    ]
    assert problems(approve([ids("conflicting_redelivery")])) == [
        ("/acknowledged_warning_ids/0", decisions.NOT_ACKNOWLEDGEABLE)
    ]
