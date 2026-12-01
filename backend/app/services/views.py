"""Read models. Everything computed here is computed on read, and a GET changes nothing.

Every query names the yard. The caller has already checked membership and the operation's
permission; ``can_read_requests`` and ``can_read_communications`` apply the conditional ones.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.core import clock, errors
from app.core.contract import comparison
from app.core.contract import inbox as inbox_rules
from app.core.contract import models as m
from app.db import records
from app.services import catalog, paging, review

SAME_SENDER_WINDOW = timedelta(days=7)


@dataclass(frozen=True)
class Message:
    """One communication with its status and the facts derived from stored data."""

    record: m.CommunicationRecord
    status: sqlite3.Row
    duplicates: tuple[str, ...]
    earlier: tuple[str, ...]
    newer: tuple[str, ...]
    request: sqlite3.Row | None

    @property
    def communication_id(self) -> str:
        return str(self.record.communication_id)

    @property
    def classification(self) -> m.Classification | None:
        value = self.status["classification"]
        return None if value is None else m.Classification(value)

    @property
    def conflicted(self) -> bool:
        return bool(self.status["has_conflicting_redelivery"])

    @property
    def mark_handled_allowed(self) -> bool:
        return (
            self.status["processing_state"] == "completed"
            and self.classification == m.Classification.NON_REQUEST
            and self.request is None
            and not self.conflicted
        )


def _order(record: m.CommunicationRecord) -> tuple:
    return (record.received_at, record.ingested_at, str(record.communication_id))


def _record(db, yard: str, communication_id: str) -> m.CommunicationRecord:
    row = db.execute(
        "SELECT record_json FROM communications WHERE yard_id = ? AND communication_id = ?",
        (yard, communication_id),
    ).fetchone()
    if row is None:
        raise errors.not_found()
    return m.CommunicationRecord.model_validate_json(row["record_json"])


def _request_row(db, yard: str, communication_id: str):
    return db.execute(
        "SELECT * FROM requests WHERE yard_id = ? AND origin_communication_id = ?",
        (yard, communication_id),
    ).fetchone()


def _status_row(db, yard: str, communication_id: str):
    return db.execute(
        "SELECT * FROM communication_status WHERE yard_id = ? AND communication_id = ?",
        (yard, communication_id),
    ).fetchone()


def _links(db, yard: str, communication_id: str) -> list[tuple[m.CommunicationRecord, str]]:
    rows = db.execute(
        "SELECT c.record_json, l.link_basis FROM communication_links l "
        "JOIN communications c ON c.yard_id = l.yard_id AND c.communication_id = l.other_id "
        "WHERE l.yard_id = ? AND l.communication_id = ?",
        (yard, communication_id),
    )
    found = [
        (m.CommunicationRecord.model_validate_json(r["record_json"]), r["link_basis"])
        for r in rows
    ]
    return sorted(found, key=lambda item: _order(item[0]))


def message(db, yard: str, communication_id: str) -> Message:
    record = _record(db, yard, communication_id)
    links = _links(db, yard, communication_id)
    own = _order(record)
    return Message(
        record=record,
        status=_status_row(db, yard, communication_id),
        duplicates=tuple(
            r["other_id"]
            for r in db.execute(
                "SELECT other_id FROM possible_duplicates "
                "WHERE yard_id = ? AND communication_id = ? ORDER BY other_id",
                (yard, communication_id),
            )
        ),
        earlier=tuple(str(o.communication_id) for o, _ in links if _order(o) < own),
        newer=tuple(str(o.communication_id) for o, _ in links if _order(o) > own),
        request=_request_row(db, yard, communication_id),
    )


def linked_messages(
    db, yard: str, communication_id: str, can_read_requests: bool
) -> list[m.LinkedMessage]:
    """Each entry reports that linked message's own current state (D-020)."""
    own = _order(_record(db, yard, communication_id))
    entries = []
    for other, basis in _links(db, yard, communication_id):
        other_id = str(other.communication_id)
        status = _status_row(db, yard, other_id)
        request = _request_row(db, yard, other_id) if can_read_requests else None
        entries.append(
            records.build(
                m.LinkedMessage,
                {
                    "communication_id": other_id,
                    "relation": "earlier" if _order(other) < own else "newer",
                    "link_basis": basis,
                    "received_at": clock.text(other.received_at),
                    "sender": None if other.sender is None else other.sender.model_dump(),
                    "subject": other.subject,
                    "processing_state": status["processing_state"],
                    "classification": status["classification"],
                    "request_id": request["request_id"] if request else None,
                    "review_state": request["review_state"] if request else None,
                    "has_conflicting_redelivery": bool(status["has_conflicting_redelivery"]),
                },
            )
        )
    return entries


def _handling(item: Message) -> dict:
    # No handling action exists in Phase 1, so every item is open with no history.
    return {
        "status": "open",
        "version": 0,
        "mark_handled_allowed": item.mark_handled_allowed,
        "reason": None,
        "note": None,
        "changed_by": None,
        "changed_at": None,
    }


def communication_detail(
    db, yard: str, communication_id: str, can_read_requests: bool
) -> m.CommunicationDetail:
    item = message(db, yard, communication_id)
    status = item.status
    failure = status["failure_code"]
    return records.build(
        m.CommunicationDetail,
        {
            "record": item.record.model_dump(mode="json"),
            "status": {
                "processing_state": status["processing_state"],
                "classification": status["classification"],
                "failure_code": failure,
                "employee_message": m.FAILURE_MESSAGES[failure] if failure else None,
                "attempt_count": status["attempt_count"],
                "processing_started_at": status["processing_started_at"],
                "next_retry_at": None,
                "possible_duplicate_of": list(item.duplicates),
                "related_messages": [
                    e.model_dump(mode="json")
                    for e in linked_messages(db, yard, communication_id, can_read_requests)
                ],
                "has_conflicting_redelivery": item.conflicted,
                "origin_request_id": item.request["request_id"] if item.request else None,
                "handling": _handling(item),
            },
            "handling_history": [],
        },
    )


def original(db, yard: str, communication_id: str) -> bytes:
    row = db.execute(
        "SELECT o.content FROM communications c "
        "JOIN originals o USING (yard_id, storage_key) "
        "WHERE c.yard_id = ? AND c.communication_id = ?",
        (yard, communication_id),
    ).fetchone()
    if row is None:
        raise errors.not_found()
    return row["content"]


# -- requests ---------------------------------------------------------------


def _same_sender_unlinked(db, yard: str, item: Message) -> bool:
    """An earlier unlinked message from the same address within seven days. Informational."""
    sender = item.record.sender
    if sender is None:
        return False
    linked = {*item.earlier, *item.newer}
    own = _order(item.record)
    earliest = datetime.min.replace(tzinfo=timezone.utc)
    received = item.record.received_at
    since = max(received - earliest, SAME_SENDER_WINDOW) - SAME_SENDER_WINDOW + earliest
    for row in db.execute(
        "SELECT record_json FROM communications WHERE yard_id = ? AND communication_id != ? "
        "AND sender_address IS NOT NULL AND lower(sender_address) = lower(?) "
        "AND received_at >= ?",
        (yard, item.communication_id, sender.address, clock.text(since)),
    ):
        other = m.CommunicationRecord.model_validate_json(row["record_json"])
        if str(other.communication_id) not in linked and _order(other) < own:
            return True
    return False


def _evaluate(db, yard: str, item: Message):
    """Content, grounded run, current warnings and current blockers of an item's request."""
    row = item.request
    content = m.RequestContent.model_validate_json(row["content_json"])
    run = m.ExtractionRunRecord.model_validate_json(
        db.execute(
            "SELECT record_json FROM extraction_runs WHERE yard_id = ? AND run_id = ?",
            (yard, row["run_id"]),
        ).fetchone()["record_json"]
    )
    conflicts = ()
    if item.conflicted:
        conflicts = tuple(
            r["quarantine_id"]
            for r in db.execute(
                "SELECT quarantine_id FROM quarantine "
                "WHERE yard_id = ? AND communication_id = ?",
                (yard, item.communication_id),
            )
        )
    attachments = item.record.attachments or []
    facts = review.MessageFacts(
        classification=item.classification,
        has_attachments=bool(attachments),
        attachment_digests=tuple(a.sha256 for a in attachments),
        possible_duplicate_of=item.duplicates,
        conflict_ids=conflicts,
        earlier=item.earlier,
        newer=item.newer,
        same_sender_unlinked=_same_sender_unlinked(db, yard, item),
    )
    warnings = review.warnings(row["request_id"], content, run.grounded, facts)
    return content, run, warnings, review.blockers(content, item.conflicted)


def _origin_of(db, yard: str, request_id: str) -> str:
    row = db.execute(
        "SELECT origin_communication_id FROM requests WHERE yard_id = ? AND request_id = ?",
        (yard, request_id),
    ).fetchone()
    if row is None:
        raise errors.not_found()
    return row["origin_communication_id"]


def request_detail(
    db, yard: str, request_id: str, can_read_communications: bool
) -> m.RequestDetail:
    item = message(db, yard, _origin_of(db, yard, request_id))
    content, run, warnings, blockers = _evaluate(db, yard, item)
    row = item.request
    latest = db.execute(
        "SELECT summary_json FROM revisions "
        "WHERE yard_id = ? AND request_id = ? AND version = ?",
        (yard, request_id, row["version"]),
    ).fetchone()
    related = (
        linked_messages(db, yard, item.communication_id, True)
        if can_read_communications
        else []
    )
    return records.build(
        m.RequestDetail,
        {
            "schema_version": m.SCHEMA_VERSION,
            "request_id": request_id,
            "yard_id": yard,
            "version": row["version"],
            "review_state": row["review_state"],
            "origin_communication_id": item.communication_id,
            "related_messages": [e.model_dump(mode="json") for e in related],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "updated_by": m.RevisionSummary.model_validate_json(
                latest["summary_json"]
            ).actor.model_dump(mode="json"),
            "content": content.model_dump(mode="json"),
            "warnings": [w.model_dump(mode="json") for w in warnings],
            "approval_blockers": [b.model_dump(mode="json") for b in blockers],
            "approval": None,
            "last_decision": None,
            "extraction": run.run.model_dump(mode="json"),
            "inventory_status": "not_assessed",
            "pricing_status": "not_calculated",
        },
    )


# -- inbox ------------------------------------------------------------------


def _attention(item: Message) -> list[m.AttentionFlag]:
    flags = m.AttentionFlag
    classification = item.classification
    checks = (
        (flags.PROCESSING_FAILED, item.status["processing_state"].startswith("failed")),
        (flags.CONFLICTING_REDELIVERY, item.conflicted),
        (flags.POSSIBLE_DUPLICATE, bool(item.duplicates)),
        (flags.NEWER_RELATED_MESSAGE, item.request is not None and bool(item.newer)),
        (
            flags.POSSIBLE_FOLLOW_UP,
            classification == m.Classification.FOLLOW_UP
            or (item.request is not None and bool(item.earlier)),
        ),
        (flags.UNCERTAIN_CLASSIFICATION, classification == m.Classification.UNCERTAIN),
        (flags.UNPROCESSED_ATTACHMENT, bool(item.record.attachments)),
    )
    return [flag for flag, present in checks if present]


def _summary(content: m.RequestContent, blockers, row) -> dict:
    """Only blocker_count is defined by the contract; the other counts are over active lines
    (ambiguity also counts job details)."""
    active = [line for line in content.lines if line.status == "active"]
    fields = [getattr(line, name) for line in active for name in m.LINE_FIELDS]
    job = [getattr(content.job_details, name) for name in m.JOB_FIELDS]
    return {
        "request_id": row["request_id"],
        "review_state": row["review_state"],
        "version": row["version"],
        "active_line_count": len(active),
        "blocker_count": len(blockers),
        "ambiguous_field_count": sum(f.state == "ambiguous" for f in [*fields, *job]),
        "missing_field_count": sum(f.state == "missing" for f in fields),
        "unselected_line_count": sum(line.match.selection is None for line in active),
    }


def _inbox_item(db, yard: str, item: Message, can_read_requests: bool) -> m.InboxItem:
    record, status, row = item.record, item.status, item.request
    attention = _attention(item)
    summary, codes, updated = None, [], status["updated_at"]
    if row is not None and can_read_requests:
        content, _, warnings, blockers = _evaluate(db, yard, item)
        summary = _summary(content, blockers, row)
        codes = sorted({w.code.value for w in warnings})
        updated = max(updated, row["updated_at"])
    else:
        # Without a visible request, only conditions of the message itself.
        shared = {c.value for c in m.WarningCode}
        codes = sorted(f.value for f in attention if f.value in shared)
    return records.build(
        m.InboxItem,
        {
            "communication_id": item.communication_id,
            "channel": "email",
            "received_at": clock.text(record.received_at),
            "ingested_at": clock.text(record.ingested_at),
            "updated_at": updated,
            "sender": None if record.sender is None else record.sender.model_dump(),
            "subject": record.subject,
            "preview": None
            if record.body_text is None
            else record.body_text[: m.Limits.PREVIEW_CHARS],
            "processing_state": status["processing_state"],
            "classification": status["classification"],
            "failure_code": status["failure_code"],
            "attachment_count": None
            if record.attachments is None
            else len(record.attachments),
            "warning_codes": codes,
            "attention": [flag.value for flag in attention],
            "handling": _handling(item),
            "related_messages": [
                e.model_dump(mode="json")
                for e in linked_messages(db, yard, item.communication_id, can_read_requests)
            ],
            "request": summary,
        },
    )


def _rows(db, yard: str) -> list[tuple[Message, inbox_rules.InboxRow]]:
    """Newest first by ingested_at, then communication_id. Reads every item of the yard:
    adequate for synthetic volumes only."""
    ids = [
        r["communication_id"]
        for r in db.execute(
            "SELECT communication_id FROM communications WHERE yard_id = ? "
            "ORDER BY ingested_at DESC, communication_id DESC",
            (yard,),
        )
    ]
    found = []
    for communication_id in ids:
        item = message(db, yard, communication_id)
        state = m.ReviewState(item.request["review_state"]) if item.request else None
        found.append((item, inbox_rules.InboxRow("open", state, _attention(item))))
    return found


@dataclass(frozen=True)
class InboxQuery:
    view: str = "needs_review"
    q: str | None = None
    sender: str | None = None
    received_from: datetime | None = None
    received_to: datetime | None = None
    review_state: str | None = None
    processing_state: str | None = None
    classification: str | None = None
    handling: str | None = None
    has_attachments: bool | None = None
    has_draft: bool | None = None
    attention: bool | None = None

    def matches(self, item: Message, row: inbox_rules.InboxRow) -> bool:
        record = item.record
        if self.q is not None:
            sender = record.sender
            haystack = [record.subject, sender and sender.address, sender and sender.name]
            if not any(self.q.casefold() in text.casefold() for text in haystack if text):
                return False
        checks = (
            (self.sender, record.sender.address if record.sender else None),
            (self.review_state, row.review_state),
            (self.processing_state, item.status["processing_state"]),
            (self.classification, item.status["classification"]),
            (self.handling, row.handling_status),
            (self.has_attachments, bool(record.attachments)),
            (self.has_draft, item.request is not None),
            (self.attention, bool(row.attention)),
        )
        if any(wanted is not None and wanted != actual for wanted, actual in checks):
            return False
        if self.received_from is not None and record.received_at < self.received_from:
            return False
        return self.received_to is None or record.received_at <= self.received_to


def inbox_page(
    db,
    yard: str,
    query: InboxQuery,
    cursor: str | None,
    limit: int,
    can_read_requests: bool,
) -> m.InboxPage:
    rows = _rows(db, yard)
    # The view and its count share one predicate (reference/inbox.py); filters only narrow.
    shown = [
        item
        for item, row in rows
        if (query.view == "all" or inbox_rules.needs_review(*row)) and query.matches(item, row)
    ]
    scope = ["inbox", yard, repr(query)]
    after = paging.decode(cursor, scope, (str, str))
    if after is not None:
        shown = [
            i for i in shown
            if [clock.text(i.record.ingested_at), i.communication_id] < after
        ]
    page, rest = shown[:limit], shown[limit:]
    next_cursor = None
    if rest:
        last = page[-1]
        next_cursor = paging.encode(
            [clock.text(last.record.ingested_at), last.communication_id], scope
        )
    return m.InboxPage(
        items=[_inbox_item(db, yard, i, can_read_requests) for i in page],
        next_cursor=next_cursor,
    )


def inbox_counts(db, yard: str, can_read_requests: bool) -> m.InboxCounts:
    """Only needs_review has a defined rule (section 16). The other counts are the plain
    reading of their names."""
    rows = _rows(db, yard)
    states = [item.status["processing_state"] for item, _ in rows]

    def drafts(state: str):
        if not can_read_requests:
            return None
        return sum(row.review_state == state for _, row in rows)

    return m.InboxCounts(
        needs_review=inbox_rules.needs_review_count([row for _, row in rows]),
        open_non_requests=sum(
            item.classification == m.Classification.NON_REQUEST
            and row.handling_status == "open"
            for item, row in rows
        ),
        processing=sum(s in ("queued", "processing") for s in states),
        failed=sum(s.startswith("failed") for s in states),
        handled=sum(row.handling_status == "handled" for _, row in rows),
        drafts=drafts("draft_ready"),
        internally_approved=drafts("internally_approved"),
        declined=drafts("declined"),
    )


# -- history and catalog ----------------------------------------------------


def revision_page(
    db, yard: str, request_id: str, cursor: str | None, limit: int
) -> m.RevisionPage:
    _origin_of(db, yard, request_id)
    scope = ["revisions", yard, request_id]
    after = paging.decode(cursor, scope, (int,)) or [0]
    rows = db.execute(
        "SELECT version, summary_json FROM revisions "
        "WHERE yard_id = ? AND request_id = ? AND version > ? ORDER BY version LIMIT ?",
        (yard, request_id, after[0], limit + 1),
    ).fetchall()
    page = rows[:limit]
    return m.RevisionPage(
        items=[m.RevisionSummary.model_validate_json(r["summary_json"]) for r in page],
        next_cursor=paging.encode([page[-1]["version"]], scope) if len(rows) > limit else None,
    )


def revision_detail(db, yard: str, request_id: str, version: int) -> m.RevisionDetail:
    row = db.execute(
        "SELECT summary_json, content_json FROM revisions "
        "WHERE yard_id = ? AND request_id = ? AND version = ?",
        (yard, request_id, version),
    ).fetchone()
    if row is None:
        raise errors.not_found()
    return m.RevisionDetail(
        summary=m.RevisionSummary.model_validate_json(row["summary_json"]),
        content=m.RevisionContent.model_validate_json(row["content_json"]),
    )


def sku_page(
    db,
    yard: str,
    filters: dict[str, str | None],
    preview_of: tuple[str, str] | None,
    cursor: str | None,
    limit: int,
) -> m.SkuPage:
    """Active SKUs of the yard. A preview compares and selects nothing."""
    version, skus = catalog.load(db, yard)
    line = None
    if preview_of is not None:
        request_id, line_id = preview_of
        _origin_of(db, yard, request_id)
        content = m.RequestContent.model_validate_json(
            db.execute(
                "SELECT content_json FROM requests WHERE yard_id = ? AND request_id = ?",
                (yard, request_id),
            ).fetchone()["content_json"]
        )
        line = next((x for x in content.lines if str(x.line_id) == line_id), None)
        if line is None:
            raise errors.invalid("Unknown line.")
    q = (filters.get("q") or "").casefold()

    def keep(sku: m.SkuSnapshot) -> bool:
        if not sku.active:
            return False
        if q and not any(
            q in text.casefold() for text in (sku.code, sku.description, sku.product) if text
        ):
            return False
        for name in ("species", "grade", "treatment"):
            wanted = filters.get(name)
            if wanted and (getattr(sku, name) or "").casefold() != wanted.casefold():
                return False
        return True

    shown = [sku for sku in skus if keep(sku)]
    scope = ["skus", yard, sorted(filters.items()), preview_of]
    after = paging.decode(cursor, scope, (str, str))
    if after is not None:
        shown = [s for s in shown if [s.code, str(s.sku_id)] > after]
    page = shown[:limit]
    return m.SkuPage(
        catalog_version=version,
        items=[
            m.SkuSearchResult(
                sku=sku, preview=None if line is None else comparison.preview(line, sku)
            )
            for sku in page
        ],
        next_cursor=paging.encode([page[-1].code, str(page[-1].sku_id)], scope)
        if len(shown) > limit
        else None,
    )
