"""Turns a grounded proposal into version 1 of a review draft, with its revision."""

from __future__ import annotations

import sqlite3

from app.core import clock
from app.core.contract import history
from app.core.contract import models as m
from app.db import records
from app.services import catalog, matching

_PROPOSED = ("state", "value", "candidates", "ambiguity_reason", "evidence")
_NOT_RUN = {
    "status": "not_run",
    "catalog_version": None,
    "matcher_version": None,
    "candidates": [],
    "selection": None,
    "last_cleared_selection": None,
}
SYSTEM = {"type": "system", "person": None}


def _field(record) -> dict:
    data = record.model_dump(mode="json")
    return {**{key: data[key] for key in _PROPOSED}, "proposal": data}


def content_from(
    grounded: m.GroundedProposal, catalog_version: str, skus: list[m.SkuSnapshot]
) -> m.RequestContent:
    """Lines keep the grounded values and the AI proposal. No SKU is selected."""
    lines = []
    for position, item in enumerate(grounded.lines, start=1):
        data = {
            "line_id": clock.new_id(),
            "position": position,
            "origin": "model",
            "status": "active",
            "removal": None,
            "raw_wording": item.source_evidence[0].quote,
            "source_evidence": [e.model_dump(mode="json") for e in item.source_evidence],
            "employee_source_spans": [],
            **{name: _field(getattr(item, name)) for name in m.LINE_FIELDS},
            "match": _NOT_RUN,
        }
        line = records.build(m.MaterialLine, data)
        match = matching.match_result(line, catalog_version, skus)
        lines.append({**data, "match": match.model_dump(mode="json")})
    job = {name: _field(getattr(grounded.job_details, name)) for name in m.JOB_FIELDS}
    return records.build(m.RequestContent, {"lines": lines, "job_details": job})


def create(
    db: sqlite3.Connection,
    yard_id: str,
    communication_id: str,
    grounded: m.GroundedProposal,
) -> str:
    """Inside the caller's transaction: the request, revision 1 and the audit entry."""
    catalog_version, skus = catalog.load(db, yard_id)
    content = content_from(grounded, catalog_version, skus)
    request_id = clock.new_id()
    created = clock.text(clock.now())
    db.execute(
        "INSERT INTO requests VALUES (?, ?, ?, ?, 1, 'draft_ready', ?, ?, ?)",
        (
            yard_id,
            request_id,
            communication_id,
            str(grounded.extraction_run_id),
            content.model_dump_json(),
            created,
            created,
        ),
    )
    stored = history.snapshot(content)
    summary = records.build(
        m.RevisionSummary,
        {
            "version": 1,
            "change_type": "model_proposal",
            "review_state": "draft_ready",
            "actor": SYSTEM,
            "created_at": created,
            "note": None,
            "operations": [],
            "changes": [],
            "decision": None,
        },
    )
    db.execute(
        "INSERT INTO revisions VALUES (?, ?, 1, ?, ?)",
        (yard_id, request_id, summary.model_dump_json(), stored.model_dump_json()),
    )
    records.audit(
        db,
        yard_id,
        m.AuditAction.REQUEST_CREATED,
        actor_type="system",
        actor_id=None,
        entity_type="request",
        entity_id=request_id,
        new_state="draft_ready",
        entity_version=1,
    )
    return request_id
