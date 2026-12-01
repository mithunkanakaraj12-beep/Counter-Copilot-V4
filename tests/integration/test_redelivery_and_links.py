"""Identity, redelivery (D-017, D-018), linking (D-014) and linked flags (D-020)."""

from tests.support import YARD_B, ADAPTER_B, MAILBOX_B, EMPLOYEE_B, codes, fixture, mail

LATER = "2026-11-25T16:00:00Z"


def flags(entries: list[dict]) -> dict[str, bool]:
    return {e["communication_id"]: e["has_conflicting_redelivery"] for e in entries}


def pair(api) -> tuple[str, str]:
    """``normal.eml`` and its reply."""
    first = api.deliver("normal.eml", "source-1")["communication_id"]
    reply = api.deliver("follow-up-reply.eml", "source-2", received_at=LATER)
    return first, reply["communication_id"]


def test_identical_redelivery_changes_nothing(api):
    first = api.deliver("normal.eml", "source-1")
    before = api.snapshot(exclude=("delivery_attempts", "audit_events"))
    again = api.deliver(
        "normal.eml",
        "source-1",
        expect=200,
        changes={"external_event_id": "another-transport-event"},
    )
    assert again["duplicate"] is True
    assert again["communication_id"] == first["communication_id"]
    assert api.snapshot(exclude=("delivery_attempts", "audit_events")) == before
    assert api.count("delivery_attempts") == 2
    assert api.count("communications") == api.count("requests") == 1


def test_conflicting_redelivery_is_quarantined_and_flagged(api):
    cid = api.deliver("normal.eml", "source-1")["communication_id"]
    record = api.communication(cid)["record"]
    draft = api.draft(cid)
    assert "unresolved_conflicting_redelivery" not in codes(draft["approval_blockers"])

    refused = api.deliver("conflict-redelivery.eml", "source-1", expect=409)
    assert refused["error"]["code"] == "conflicting_redelivery"

    detail = api.communication(cid)
    assert detail["record"] == record  # nothing overwritten or merged
    assert detail["status"]["has_conflicting_redelivery"] is True
    assert api.get("downloadOriginal", communication_id=cid).content == fixture("normal.eml")
    assert api.count("communications") == api.count("requests") == 1
    (held,) = api.rows("SELECT * FROM quarantine")
    assert fixture("conflict-redelivery.eml") in held.values()

    after = api.draft(cid)
    assert after["version"] == draft["version"] and after["content"] == draft["content"]
    assert "conflicting_redelivery" in codes(after["warnings"])
    assert "unresolved_conflicting_redelivery" in codes(after["approval_blockers"])
    assert "conflicting_redelivery" in api.item(cid, "needs_review")["attention"]


def test_a_conflict_survives_a_later_identical_redelivery(api):
    cid = api.deliver("normal.eml", "source-1")["communication_id"]
    api.deliver("conflict-redelivery.eml", "source-1", expect=409)
    api.deliver("normal.eml", "source-1", expect=200)
    assert api.communication(cid)["status"]["has_conflicting_redelivery"] is True


def test_each_new_conflict_changes_the_warning_id(api):
    cid = api.deliver("normal.eml", "source-1")["communication_id"]

    def warning() -> str:
        (found,) = [
            w for w in api.draft(cid)["warnings"] if w["code"] == "conflicting_redelivery"
        ]
        return found["warning_id"]

    api.deliver("conflict-redelivery.eml", "source-1", expect=409)
    first = warning()
    assert warning() == first
    api.deliver(mail("Please quote 7 sheets of 7/16 OSB."), "source-1", expect=409)
    assert warning() != first


def test_a_conflicted_non_request_cannot_be_marked_handled(api):
    cid = api.deliver("non-request.eml", "source-1")["communication_id"]
    assert api.communication(cid)["status"]["handling"]["mark_handled_allowed"] is True
    api.deliver(mail("Different words entirely."), "source-1", expect=409)
    assert api.communication(cid)["status"]["handling"]["mark_handled_allowed"] is False
    assert cid in [i["communication_id"] for i in api.inbox()]


def test_reply_headers_link_both_directions_without_merging(api):
    first, reply = pair(api)
    (down,) = api.communication(first)["status"]["related_messages"]
    (up,) = api.communication(reply)["status"]["related_messages"]
    assert (down["communication_id"], down["relation"]) == (reply, "newer")
    assert (up["communication_id"], up["relation"]) == (first, "earlier")
    assert down["link_basis"] == up["link_basis"] == "reply_headers"

    old, new = api.draft(first), api.draft(reply)
    assert old["request_id"] != new["request_id"]
    assert old["version"] == 1 and len(old["content"]["lines"]) == 2
    # The quoted earlier order is not extracted again.
    assert [line["quantity"]["value"] for line in new["content"]["lines"]] == ["12"]
    assert "newer_related_message" in codes(old["warnings"])
    assert "possible_follow_up" in codes(new["warnings"])


def test_a_reply_that_arrives_first_is_linked_when_the_original_arrives(api):
    reply = api.deliver("follow-up-reply.eml", received_at=LATER)["communication_id"]
    assert api.communication(reply)["status"]["related_messages"] == []
    first = api.deliver("normal.eml")["communication_id"]
    (up,) = api.communication(reply)["status"]["related_messages"]
    assert (up["communication_id"], up["relation"]) == (first, "earlier")


def test_provider_thread_id_links(api):
    first = api.deliver(mail("Need 3 sheets 7/16 OSB."), thread_id="t-1")["communication_id"]
    second = api.deliver(
        mail("Also 4 sheets 7/16 OSB.", subject="More"), thread_id="t-1", received_at=LATER
    )["communication_id"]
    (entry,) = api.communication(second)["status"]["related_messages"]
    assert (entry["communication_id"], entry["link_basis"]) == (first, "provider_thread")


def test_the_same_sender_and_subject_never_link(api):
    first = api.deliver(mail("Need 3 sheets 7/16 OSB."))["communication_id"]
    second = api.deliver(mail("Need 4 sheets 7/16 OSB."), received_at=LATER)[
        "communication_id"
    ]
    for cid in (first, second):
        assert api.communication(cid)["status"]["related_messages"] == []
    assert "possible_follow_up_same_sender" in codes(api.draft(second)["warnings"])
    assert "possible_follow_up_same_sender" not in codes(api.draft(first)["warnings"])


def test_linked_entry_reports_the_linked_messages_own_conflict(api):
    """D-020: the flag on an entry is the state of the message the entry points to."""
    first, reply = pair(api)
    assert flags(api.communication(reply)["status"]["related_messages"]) == {first: False}

    api.deliver("conflict-redelivery.eml", "source-1", expect=409)

    for detail in (api.communication(reply)["status"], api.draft(reply)):
        assert flags(detail["related_messages"]) == {first: True}
    assert flags(api.item(reply)["related_messages"]) == {first: True}
    assert api.communication(reply)["status"]["has_conflicting_redelivery"] is False
    # The other direction describes the unconflicted reply.
    for detail in (api.communication(first)["status"], api.draft(first)):
        assert flags(detail["related_messages"]) == {reply: False}
    assert flags(api.item(first)["related_messages"]) == {reply: False}
    # A neighbour's conflict neither blocks the reply nor warns as its own.
    other = api.draft(reply)
    assert "unresolved_conflicting_redelivery" not in codes(other["approval_blockers"])
    assert "conflicting_redelivery" not in codes(other["warnings"])


def test_linked_flag_follows_a_conflict_on_the_reply(api):
    first, reply = pair(api)
    api.deliver(mail("Something else."), "source-2", expect=409)
    assert flags(api.communication(first)["status"]["related_messages"]) == {reply: True}
    assert flags(api.communication(reply)["status"]["related_messages"]) == {first: False}


def test_identical_content_under_a_new_source_id_is_only_a_possible_duplicate(api):
    first = api.deliver("normal.eml", "source-1")["communication_id"]
    second = api.deliver("normal.eml", "source-9")["communication_id"]
    assert first != second
    assert api.communication(second)["status"]["possible_duplicate_of"] == [first]
    assert api.count("requests") == 2
    assert "possible_duplicate" in codes(api.draft(second)["warnings"])
    assert "possible_duplicate" in api.item(second)["attention"]


def test_identity_links_and_duplicates_never_cross_yards(api):
    first = api.deliver("normal.eml", "source-1")["communication_id"]
    other = api.deliver(
        "follow-up-reply.eml", "source-1", token=ADAPTER_B, mailbox=MAILBOX_B
    )["communication_id"]
    same = api.deliver("normal.eml", "source-2", token=ADAPTER_B, mailbox=MAILBOX_B)[
        "communication_id"
    ]
    assert len({first, other, same}) == 3
    assert api.communication(first)["status"]["related_messages"] == []
    theirs = api.communication(same, yard=YARD_B, token=EMPLOYEE_B)["status"]
    assert theirs["possible_duplicate_of"] == []
    assert [e["communication_id"] for e in theirs["related_messages"]] == [other]
