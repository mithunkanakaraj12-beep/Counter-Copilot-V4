"""Small shared queries and append-only records."""

from __future__ import annotations

import json
import sqlite3
import uuid

from app.core import clock
from app.core.contract import models as m


def build(model, data: dict):
    """Validate a payload the way a client would read it: from JSON."""
    return model.model_validate_json(json.dumps(data))


def audit(
    db: sqlite3.Connection,
    yard_id: str,
    action: m.AuditAction,
    *,
    actor_type: str,
    actor_id: str | None,
    entity_type: str,
    entity_id: str | None,
    trace_id: uuid.UUID | None = None,
    previous_state: str | None = None,
    new_state: str | None = None,
    entity_version: int | None = None,
    reason: str | None = None,
    auth_method: str | None = None,
    permission: m.Permission | None = None,
) -> None:
    event = build(
        m.AuditEvent,
        {
            "audit_id": clock.new_id(),
            "yard_id": yard_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": action.value,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "previous_state": previous_state,
            "new_state": new_state,
            "entity_version": entity_version,
            "reason": reason,
            "auth_method": auth_method,
            "permission_used": permission.value if permission else None,
            "trace_id": str(trace_id or uuid.uuid4()),
            "occurred_at": clock.text(clock.now()),
        },
    )
    db.execute(
        "INSERT INTO audit_events VALUES (?, ?, ?)",
        (str(event.audit_id), yard_id, event.model_dump_json()),
    )


def security_log(db: sqlite3.Connection, source: str, trace_id: uuid.UUID) -> None:
    """Unauthenticated attempts: no payload and no credential."""
    entry = build(
        m.SecurityLogEntry,
        {
            "entry_id": clock.new_id(),
            "source": source[:500],
            "error_code": m.ErrorCode.UNAUTHENTICATED.value,
            "trace_id": str(trace_id),
            "occurred_at": clock.text(clock.now()),
        },
    )
    db.execute(
        "INSERT INTO security_log VALUES (?, ?)", (str(entry.entry_id), entry.model_dump_json())
    )
