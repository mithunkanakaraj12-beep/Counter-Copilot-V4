"""Synthetic email intake (contract section 1, D-017, D-018).

Order: limits, metadata, hash, bounded parse, mailbox, identity, then one transaction for
the original, record, job and links. The adapter is authenticated before this is called.

Identity is exactly the contract's ``(yard, integration, external_message_id)``. The ID is
taken as supplied; how a real mail path produces a stable one is undecided (U-03).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import NoReturn

from pydantic import ValidationError

from app.core import clock, errors
from app.core.config import AdapterCredential
from app.core.contract import email_derivation
from app.core.contract import models as m
from app.db import records
from app.db.database import Database
from app.services import parsing

Parser = Callable[[bytes], m.ParsedContent]
AUTH_METHOD = "development_adapter_token"


@dataclass(frozen=True)
class Accepted:
    status: int  # 202 new, 200 identical redelivery
    body: m.InboundAccepted


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pointer(location: tuple) -> str:
    return "".join(f"/{str(p).replace('~', '~0').replace('/', '~1')[:100]}" for p in location)


def _claimed_id(metadata: bytes | None, key: str) -> str | None:
    """Best-effort ID for the attempt log of a rejected submission."""
    try:
        value = json.loads(metadata)[key]
        value.encode("utf-8")  # the standard parser lets lone surrogates through
    except Exception:
        return None
    return value if isinstance(value, str) and 0 < len(value) <= 512 else None


class IntakeService:
    def __init__(self, database: Database, parser: Parser):
        self.database = database
        self.parser = parser

    # -- entry point --------------------------------------------------------

    def ingest(
        self,
        credential: AdapterCredential,
        metadata: bytes,
        raw: bytes,
        trace_id: uuid.UUID | None = None,
    ) -> Accepted:
        trace_id = trace_id or uuid.uuid4()
        if len(raw) > m.Limits.RAW_EMAIL_BYTES or len(metadata) > m.Limits.JSON_BYTES:
            raise errors.too_large()
        try:
            event = m.InboundEmailEvent.model_validate_json(metadata)
        except ValidationError as error:
            details = [
                m.ErrorDetail(location=_pointer(item["loc"]), message=item["msg"])
                for item in error.errors(include_url=False, include_input=False)[:20]
            ]
            self.reject(
                credential,
                errors.ApiError(
                    422,
                    m.ErrorCode.VALIDATION_FAILED,
                    "The intake metadata is not valid.",
                    details,
                ),
                raw,
                metadata,
                trace_id,
            )
        if event.original_sha256 != _digest(raw):
            self.reject(
                credential,
                errors.ApiError(
                    422,
                    m.ErrorCode.ORIGINAL_HASH_MISMATCH,
                    "original_sha256 does not match the uploaded bytes.",
                ),
                raw,
                metadata,
                trace_id,
            )
        parsed = self._parse(raw)
        yard = str(credential.yard_id)
        if not self._reaches_mailbox(yard, event.envelope_recipients):
            self.reject(
                credential,
                errors.invalid(
                    "No configured yard mailbox is among the envelope recipients.",
                    "/envelope_recipients",
                ),
                raw,
                metadata,
                trace_id,
                parsed=parsed,
            )
        return self._store(credential, event, raw, metadata, parsed, trace_id)

    def reject(
        self,
        credential: AdapterCredential,
        error: errors.ApiError,
        raw: bytes | None,
        metadata: bytes | None,
        trace_id: uuid.UUID,
        parsed: m.ParsedContent | None = None,
        is_email: bool = True,
    ) -> NoReturn:
        """Quarantine and audit an authenticated submission, then raise ``error``.

        A submission over any limit is answered 413 instead and nothing is stored.
        ``is_email`` is false when the bytes are an unusable HTTP body rather than the
        ``original`` part, so the email parser's limits do not apply to them."""
        if raw is not None and is_email:
            if len(raw) > m.Limits.RAW_EMAIL_BYTES:
                raise errors.too_large()
            if parsed is None:
                self._parse(raw)
        yard = str(credential.yard_id)
        error.trace_id = trace_id
        with self.database.write() as db:
            attempt = self._attempt(
                db,
                credential,
                _claimed_id(metadata, "external_message_id"),
                _claimed_id(metadata, "external_event_id"),
                None if raw is None else _digest(raw),
                "rejected_quarantined",
                error.code,
            )
            self._quarantine(db, yard, attempt, None, raw or b"", metadata)
            records.audit(
                db,
                yard,
                m.AuditAction.INTAKE_REJECTED_QUARANTINED,
                actor_type="integration",
                actor_id=str(credential.integration_id),
                entity_type="delivery_attempt",
                entity_id=attempt,
                trace_id=trace_id,
                reason=error.code.value,
                auth_method=AUTH_METHOD,
            )
        raise error

    # -- steps --------------------------------------------------------------

    def _parse(self, raw: bytes) -> m.ParsedContent:
        try:
            return self.parser(raw)
        except parsing.LimitExceeded as error:
            raise errors.too_large(
                f"Over the {error.limit} limit. Nothing was stored."
            ) from error
        except parsing.ParserCrashed as error:
            raise errors.unavailable() from error

    def _reaches_mailbox(self, yard: str, recipients: list[str]) -> bool:
        with self.database.read() as db:
            configured = {
                row["address"]
                for row in db.execute(
                    "SELECT address FROM yard_mailboxes WHERE yard_id = ?", (yard,)
                )
            }
        return any(address.casefold() in configured for address in recipients)

    def _attempt(
        self, db, credential, message_id, event_id, raw_sha256, outcome, error_code
    ) -> str:
        attempt = records.build(
            m.DeliveryAttempt,
            {
                "attempt_id": clock.new_id(),
                "yard_id": str(credential.yard_id),
                "integration_id": str(credential.integration_id),
                "external_message_id": message_id,
                "external_event_id": event_id,
                "raw_sha256": raw_sha256,
                "outcome": outcome,
                "error_code": None if error_code is None else error_code.value,
                "occurred_at": clock.text(clock.now()),
            },
        )
        db.execute(
            "INSERT INTO delivery_attempts VALUES (?, ?, ?, ?, ?)",
            (
                str(attempt.attempt_id),
                str(attempt.yard_id),
                outcome,
                attempt.model_dump_json(),
                clock.text(attempt.occurred_at),
            ),
        )
        return str(attempt.attempt_id)

    def _quarantine(self, db, yard, attempt, communication_id, raw, metadata) -> None:
        db.execute(
            "INSERT INTO quarantine VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                yard,
                clock.new_id(),
                attempt,
                communication_id,
                _digest(raw),
                raw,
                metadata,
                clock.text(clock.now()),
            ),
        )

    def _store(self, credential, event, raw, metadata, parsed, trace_id) -> Accepted:
        yard, integration = str(credential.yard_id), str(credential.integration_id)
        fingerprint = email_derivation.content_fingerprint(raw, parsed)
        digest = _digest(raw)
        with self.database.write() as db:
            existing = db.execute(
                "SELECT c.communication_id, c.content_fingerprint, s.processing_state, "
                "o.sha256 FROM communications c "
                "JOIN communication_status s USING (yard_id, communication_id) "
                "JOIN originals o USING (yard_id, storage_key) "
                "WHERE c.yard_id = ? AND c.integration_id = ? AND c.external_message_id = ?",
                (yard, integration, event.external_message_id),
            ).fetchone()
            if existing is None:
                return self._create(
                    db, credential, event, raw, parsed, fingerprint, digest, trace_id
                )
            communication_id = existing["communication_id"]
            identical = existing["content_fingerprint"] == fingerprint
            outcome = "duplicate" if identical else "conflict_quarantined"
            attempt = self._attempt(
                db,
                credential,
                event.external_message_id,
                event.external_event_id,
                digest,
                outcome,
                None if identical else m.ErrorCode.CONFLICTING_REDELIVERY,
            )
            if not identical:
                # The first record is untouched; only its status says a conflict exists.
                self._quarantine(db, yard, attempt, communication_id, raw, metadata)
                db.execute(
                    "UPDATE communication_status SET has_conflicting_redelivery = 1, "
                    "updated_at = ? WHERE yard_id = ? AND communication_id = ?",
                    (clock.text(clock.now()), yard, communication_id),
                )
            records.audit(
                db,
                yard,
                m.AuditAction.INTAKE_DUPLICATE
                if identical
                else m.AuditAction.INTAKE_CONFLICT_QUARANTINED,
                actor_type="integration",
                actor_id=integration,
                entity_type="communication",
                entity_id=communication_id,
                trace_id=trace_id,
                auth_method=AUTH_METHOD,
            )
        if identical:
            return Accepted(
                200,
                records.build(
                    m.InboundAccepted,
                    {
                        "communication_id": communication_id,
                        "duplicate": True,
                        "processing_state": existing["processing_state"],
                        "original_sha256": existing["sha256"],
                    },
                ),
            )
        # Raised only after the transaction has committed the quarantine.
        error = errors.ApiError(
            409,
            m.ErrorCode.CONFLICTING_REDELIVERY,
            "This message ID was already received with different content. "
            "The new content is quarantined.",
        )
        error.trace_id = trace_id
        raise error

    def _create(
        self, db, credential, event, raw, parsed, fingerprint, digest, trace_id
    ) -> Accepted:
        yard, integration = str(credential.yard_id), str(credential.integration_id)
        communication_id = clock.new_id()
        storage_key = f"{yard}/{clock.new_id()}"
        ingested = clock.text(clock.now())
        received = clock.text(event.received_at)
        record = records.build(
            m.CommunicationRecord,
            {
                **parsed.model_dump(mode="json"),
                "communication_id": communication_id,
                "yard_id": yard,
                "integration_id": integration,
                "channel": "email",
                "direction": "inbound",
                "external_message_id": event.external_message_id,
                "provider_thread_id": event.provider_thread_id,
                "content_fingerprint": fingerprint,
                "received_at": received,
                "ingested_at": ingested,
                "envelope_recipients": event.envelope_recipients,
                "provider_metadata": event.provider_metadata,
                "original": {
                    "media_type": "message/rfc822",
                    "size_bytes": len(raw),
                    "sha256": digest,
                    "stored_at": ingested,
                },
            },
        )
        thread = record.thread
        rfc_id = thread.rfc_message_id if thread else None
        refs = []
        if thread:
            refs = [r for r in dict.fromkeys(thread.in_reply_to + thread.references) if r != rfc_id]
        duplicates = [
            row["communication_id"]
            for row in db.execute(
                "SELECT communication_id FROM communications WHERE yard_id = ? AND "
                "(content_fingerprint = ? OR (rfc_message_id IS NOT NULL AND rfc_message_id = ?)) "
                "ORDER BY ingested_at, communication_id",
                (yard, fingerprint, rfc_id),
            )
        ]
        db.execute(
            "INSERT INTO originals VALUES (?, ?, ?, ?, ?)",
            (yard, storage_key, digest, raw, ingested),
        )
        db.execute(
            "INSERT INTO communications VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                yard,
                communication_id,
                integration,
                event.external_message_id,
                storage_key,
                record.model_dump_json(),
                fingerprint,
                rfc_id,
                event.provider_thread_id,
                record.sender.address if record.sender else None,
                received,
                ingested,
            ),
        )
        db.executemany(
            "INSERT INTO message_refs VALUES (?, ?, ?)",
            [(yard, communication_id, ref) for ref in refs],
        )
        readable = parsed.parse_status == "parsed"
        state = "queued" if readable else "failed_terminal"
        db.execute(
            "INSERT INTO communication_status (yard_id, communication_id, processing_state, "
            "failure_code, updated_at) VALUES (?, ?, ?, ?, ?)",
            (yard, communication_id, state, None if readable else "parse_failed", ingested),
        )
        db.executemany(
            "INSERT INTO possible_duplicates VALUES (?, ?, ?)",
            [(yard, communication_id, other) for other in duplicates],
        )
        self._link(db, yard, communication_id, rfc_id, refs, event.provider_thread_id, ingested)
        db.execute(
            "INSERT INTO processing_jobs VALUES (?, ?, ?, ?, ?)",
            (
                clock.new_id(),
                yard,
                communication_id,
                "queued" if readable else "failed",
                ingested,
            ),
        )
        self._attempt(
            db,
            credential,
            event.external_message_id,
            event.external_event_id,
            digest,
            "accepted",
            None,
        )
        records.audit(
            db,
            yard,
            m.AuditAction.INTAKE_ACCEPTED,
            actor_type="integration",
            actor_id=integration,
            entity_type="communication",
            entity_id=communication_id,
            trace_id=trace_id,
            new_state=state,
            auth_method=AUTH_METHOD,
        )
        return Accepted(
            202,
            records.build(
                m.InboundAccepted,
                {
                    "communication_id": communication_id,
                    "duplicate": False,
                    "processing_state": state,
                    "original_sha256": digest,
                },
            ),
        )

    def _link(
        self,
        db: sqlite3.Connection,
        yard: str,
        communication_id: str,
        rfc_id: str | None,
        refs: list[str],
        thread_id: str | None,
        at: str,
    ) -> None:
        """Reply headers matching a Message-ID in this yard, or the same provider thread ID.
        A matching sender never links."""
        found: dict[str, str] = {}
        for ref in refs:
            for row in db.execute(
                "SELECT communication_id FROM communications "
                "WHERE yard_id = ? AND rfc_message_id = ?",
                (yard, ref),
            ):
                found[row["communication_id"]] = "reply_headers"
        if rfc_id is not None:
            for row in db.execute(
                "SELECT communication_id FROM message_refs WHERE yard_id = ? AND ref = ?",
                (yard, rfc_id),
            ):
                found[row["communication_id"]] = "reply_headers"
        if thread_id is not None:
            for row in db.execute(
                "SELECT communication_id FROM communications "
                "WHERE yard_id = ? AND provider_thread_id = ?",
                (yard, thread_id),
            ):
                found.setdefault(row["communication_id"], "provider_thread")
        found.pop(communication_id, None)
        for other, basis in found.items():
            db.executemany(
                "INSERT INTO communication_links VALUES (?, ?, ?, ?)",
                [(yard, communication_id, other, basis), (yard, other, communication_id, basis)],
            )
            db.execute(
                "UPDATE communication_status SET updated_at = ? "
                "WHERE yard_id = ? AND communication_id = ?",
                (at, yard, other),
            )
