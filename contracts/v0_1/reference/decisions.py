"""Checks a decision's warning IDs against the request's current warnings (D-019).

The decision models already refuse duplicate IDs and false positives that are not
acknowledged. These checks need the warnings recomputed inside the decision transaction,
so a backend must run them there.
"""

from __future__ import annotations

from collections.abc import Sequence

import models as m

NOT_CURRENT = "Not a current warning of this request."
NOT_ACKNOWLEDGEABLE = "This warning cannot be acknowledged."
NOT_HEURISTIC = "Only heuristic warnings can be marked as false positives."


def warning_id_errors(
    decision: m.ApproveInternal | m.Decline, current: Sequence[m.ReviewWarning]
) -> list[m.ErrorDetail]:
    """Empty means every ID is usable. Otherwise the whole decision is refused with
    422 validation_failed. An unknown ID and a stale one look the same: not current."""
    by_id = {warning.warning_id: warning for warning in current}
    errors: list[m.ErrorDetail] = []

    def check(name: str, usable, message: str) -> None:
        for index, warning_id in enumerate(getattr(decision, name)):
            warning = by_id.get(warning_id)
            problem = NOT_CURRENT if warning is None else None
            if warning is not None and not usable(warning.code):
                problem = message
            if problem:
                errors.append(m.ErrorDetail(location=f"/{name}/{index}", message=problem))

    if isinstance(decision, m.ApproveInternal):
        check(
            "acknowledged_warning_ids",
            lambda code: code not in m.OPERATOR_RESOLVED_WARNINGS,
            NOT_ACKNOWLEDGEABLE,
        )
    check(
        "false_positive_warning_ids",
        lambda code: code in m.HEURISTIC_WARNINGS,
        NOT_HEURISTIC,
    )
    return errors
