"""D-020: a linked-message entry shows that message's own conflict, and nothing more.

These check contract shapes and one reference rule. Setting the flag from the linked
message's stored state needs an application.
"""

from __future__ import annotations

import json

import pytest

import models as m
from reference import inbox
from test_conflicts import (
    BLOCKER,
    CONFLICT,
    accepted,
    conflict_blocker,
    conflicted_non_request,
    inbox_item,
    rejected,
)
from test_contract import SPEC, UUID_A, example, non_request

FIELD = "has_conflicting_redelivery"
OWNERS = ("RequestDetail", "CommunicationStatus", "InboxItem")


def linked(flag=True) -> dict:
    entry = example("request-detail.linked-conflict.json")["related_messages"][0]
    return {**entry, FIELD: flag}


def owner(component: str, entry: dict) -> dict:
    """Each structure that lists linked messages, with one entry and no conflict of its own."""
    if component == "RequestDetail":
        data = example("request-detail.linked-conflict.json")
    elif component == "CommunicationStatus":
        data = non_request(False)["status"]
    else:
        data = inbox_item(allowed=True, attention=())
    return {**data, "related_messages": [entry]}


def test_the_field_is_a_required_boolean_in_the_schema():
    schema = SPEC["components"]["schemas"]["LinkedMessage"]
    assert FIELD in schema["required"]
    assert schema["properties"][FIELD]["type"] == "boolean"
    assert "default" not in schema["properties"][FIELD]
    for name in OWNERS:
        items = SPEC["components"]["schemas"][name]["properties"]["related_messages"]["items"]
        assert items == {"$ref": "#/components/schemas/LinkedMessage"}


@pytest.mark.parametrize("component", OWNERS)
@pytest.mark.parametrize("flag", [True, False])
def test_both_values_are_accepted_wherever_linked_messages_appear(component, flag):
    accepted("LinkedMessage", linked(flag))
    accepted(component, owner(component, linked(flag)))


@pytest.mark.parametrize("component", OWNERS)
def test_an_entry_without_the_field_is_refused(component):
    entry = linked()
    del entry[FIELD]
    rejected("LinkedMessage", entry)
    rejected(component, owner(component, entry))


def test_the_field_is_never_null():
    rejected("LinkedMessage", linked(None))


@pytest.mark.parametrize("value", ["true", "false", 0, 1])
def test_only_a_real_boolean_is_accepted(value):
    rejected("LinkedMessage", linked(value))


def test_the_example_shows_the_linked_conflict_without_blocking_the_request():
    data = example("request-detail.linked-conflict.json")
    accepted("RequestDetail", data)
    (entry,) = data["related_messages"]
    assert entry[FIELD] is True
    assert entry["communication_id"] != data["origin_communication_id"]
    assert data["approval_blockers"] == []
    assert CONFLICT not in [w["code"] for w in data["warnings"]]


@pytest.mark.parametrize("state", [state.value for state in m.ReviewState])
def test_a_linked_conflict_needs_no_blocker_in_any_review_state(state):
    if state == "draft_ready":
        data = example("request-detail.linked-conflict.json")
    else:
        data = example("request-detail.approved.json")
        if state == "declined":
            data.update(review_state="declined", approval=None)
    data["related_messages"] = [linked(True)]
    assert data["review_state"] == state and data["approval_blockers"] == []
    accepted("RequestDetail", data)


def test_a_linked_conflict_cannot_justify_a_blocker():
    """The blocker still follows only the request's own conflict warning (D-018)."""
    data = example("request-detail.linked-conflict.json")
    data["approval_blockers"] = [conflict_blocker()]
    assert data["approval_blockers"][0]["code"] == BLOCKER
    rejected("RequestDetail", data)


def test_a_linked_conflict_does_not_hide_the_requests_own_conflict():
    data = example("request-detail.conflict.json")
    data["related_messages"] = [linked(False)]
    accepted("RequestDetail", data)  # own conflict, clean linked message
    data["related_messages"] = [linked(True)]
    accepted("RequestDetail", data)
    data["approval_blockers"] = []
    rejected("RequestDetail", data)


def test_a_linked_conflict_does_not_restrict_mark_handled():
    status = owner("CommunicationStatus", linked(True))
    assert status[FIELD] is False and status["handling"]["mark_handled_allowed"] is True
    accepted("CommunicationStatus", status)
    item = owner("InboxItem", linked(True))
    assert item["attention"] == [] and item["handling"]["mark_handled_allowed"] is True
    accepted("InboxItem", item)


def test_the_flag_is_independent_of_the_owners_own_state():
    status = conflicted_non_request(False, allowed=False)["status"]
    accepted("CommunicationStatus", {**status, "related_messages": [linked(False)]})


def test_a_linked_conflict_does_not_change_the_default_view():
    """The view reads the item's own flags: only the conflicted message itself is held."""
    approved = m.ReviewState.INTERNALLY_APPROVED
    item = owner("InboxItem", linked(True))
    item["request"] = {**inbox_item(blockers=0)["request"], "review_state": approved.value}
    item["request"]["request_id"] = UUID_A
    parsed = m.InboxItem.model_validate_json(json.dumps(item))
    assert not inbox.needs_review(parsed.handling.status, approved, parsed.attention)
    assert inbox.needs_review("open", approved, [m.AttentionFlag.CONFLICTING_REDELIVERY])
