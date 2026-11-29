"""Which items belong to the default inbox view. A reference rule; nothing queries storage."""

from __future__ import annotations

from collections.abc import Collection

import models as m

_FINISHED = (m.ReviewState.INTERNALLY_APPROVED, m.ReviewState.DECLINED)


def needs_review(
    handling_status: str,
    review_state: m.ReviewState | None,
    attention: Collection[m.AttentionFlag],
) -> bool:
    """review_state is the origin request's state, or None when there is no request. The
    server applies this to every item, whether or not the caller may read requests."""
    if m.AttentionFlag.CONFLICTING_REDELIVERY in attention:
        return True  # D-018: unresolved conflicts never leave the default view.
    if handling_status != "open":
        return False
    return review_state not in _FINISHED or bool(attention)
