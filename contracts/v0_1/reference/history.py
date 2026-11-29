"""What a revision records (D-019). Pure comparison of two stored request contents."""

from __future__ import annotations

import json

import models as m


def snapshot(content: m.RequestContent) -> m.RevisionContent:
    """Content as history stores it: without the live evaluation computed on read."""
    data = content.model_dump(mode="json")
    for line in data["lines"]:
        if line["match"]["selection"]:
            line["match"]["selection"].pop("current", None)
    return m.RevisionContent.model_validate_json(json.dumps(data))


def _field(record) -> m.ChangeValue:
    value = record.value
    if isinstance(value, m.Dimensions):
        value = value.text
    return m.ChangeValue(
        state=record.state, text=None if value is None else str(value), sku_id=None
    )


def _sku(line) -> m.ChangeValue | None:
    """Read only from the stored selection, never from a catalog."""
    selection = line.match.selection
    if selection is None:
        return None
    return m.ChangeValue(state=None, text=selection.sku.code, sku_id=selection.sku.sku_id)


def _change(scope: str, line_id, name: str, before, after) -> list[m.FieldChange]:
    if before == after:
        return []
    target = m.Target(scope=scope, line_id=line_id, field=name)
    return [m.FieldChange(target=target, before=before, after=after)]


def field_changes(before: m.RequestContent, after: m.RequestContent) -> list[m.FieldChange]:
    """Net changes to existing lines and job details. Added, removed and restored lines
    produce nothing here; the edit's operations record them."""
    earlier = {line.line_id: line for line in before.lines}
    changes: list[m.FieldChange] = []
    for line in after.lines:
        old = earlier.get(line.line_id)
        if old is None:
            continue
        for name in m.LINE_FIELDS:
            pair = _field(getattr(old, name)), _field(getattr(line, name))
            changes += _change("line", line.line_id, name, *pair)
        changes += _change("line", line.line_id, "sku", _sku(old), _sku(line))
    for name in m.JOB_FIELDS:
        pair = (
            _field(getattr(before.job_details, name)),
            _field(getattr(after.job_details, name)),
        )
        changes += _change("job_detail", None, name, *pair)
    return changes
