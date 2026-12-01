"""Inbox filtering and paging, and the demonstration over a real HTTP server."""

from app import demo
from tests.support import FIXTURES, mail

NAMES = (
    "normal.eml",
    "correction.eml",
    "missing-units.eml",
    "non-request.eml",
    "malformed.eml",
    "attachment.eml",
)


def seed(api) -> list[str]:
    return [api.deliver(name)["communication_id"] for name in NAMES]


def ids(items) -> list[str]:
    return [item["communication_id"] for item in items]


def test_newest_first_and_the_count_matches_the_view(api):
    delivered = seed(api)
    assert ids(api.inbox()) == delivered[::-1]
    counts = api.counts()
    assert counts["needs_review"] == len(api.inbox()) == len(NAMES)
    assert counts["drafts"] == 4
    assert (counts["failed"], counts["open_non_requests"], counts["processing"]) == (1, 1, 0)
    assert counts["handled"] == counts["internally_approved"] == counts["declined"] == 0


def test_paging_returns_every_item_once_even_when_mail_arrives(api):
    delivered = seed(api)
    seen, cursor = [], None
    for _ in range(len(NAMES)):
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = api.get("listInbox", params=params)
        seen += ids(page["items"])
        cursor = page["next_cursor"]
        api.deliver(mail(f"Need {len(seen)} sheets 7/16 OSB."))
        if cursor is None:
            break
    assert seen == delivered[::-1]


def test_a_cursor_belongs_to_one_query(api):
    seed(api)
    cursor = api.get("listInbox", params={"limit": 1})["next_cursor"]
    api.get("listInbox", params={"cursor": cursor, "view": "all"}, expect=422)


def test_filters_narrow_the_view(api):
    normal, correction, missing, thanks, broken, attached = seed(api)
    cases = [
        ({"classification": "non_request"}, [thanks]),
        ({"processing_state": "failed_terminal"}, [broken]),
        ({"has_attachments": "true"}, [attached]),
        ({"has_draft": "false"}, [broken, thanks]),
        ({"review_state": "draft_ready"}, [attached, missing, correction, normal]),
        ({"q": "studs"}, [missing]),
        ({"sender": "nobody@example.test"}, []),
        ({"received_from": "2026-11-26T00:00:00Z"}, []),
        ({"handling": "handled"}, []),
    ]
    for params, expected in cases:
        assert ids(api.inbox(**params)) == expected, params


def test_request_summary_counts(api):
    cid = api.deliver("missing-units.eml")["communication_id"]
    summary = api.item(cid)["request"]
    draft = api.draft(cid)
    assert summary["active_line_count"] == summary["unselected_line_count"] == 1
    assert summary["blocker_count"] == len(draft["approval_blockers"])
    assert summary["missing_field_count"] >= 1


def test_demonstration_runs_over_real_http(capsys):
    demo.run()
    output = capsys.readouterr().out
    assert "409 conflicting redelivery" in output and "conflicting_redelivery" in output
    assert "7 of 7 downloads are byte-identical" in output
    assert "selected=None" in output
    assert (FIXTURES / "normal.eml").exists()
