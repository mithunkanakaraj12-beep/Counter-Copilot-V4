"""The default inbox view and its count (D-019). A reference rule; nothing queries storage.

The view, its count and the filters share one predicate: the count is the size of the
unfiltered view, and filters only narrow a view.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from typing import NamedTuple

import models as m

_DISPOSITIONED = (m.ReviewState.INTERNALLY_APPROVED, m.ReviewState.DECLINED)


class InboxRow(NamedTuple):
    handling_status: str
    review_state: m.ReviewState | None  # of the origin request, None without one
    attention: Collection[m.AttentionFlag]


def needs_review(
    handling_status: str,
    review_state: m.ReviewState | None,
    attention: Collection[m.AttentionFlag],
) -> bool:
    """The server applies this to every item, whether or not the caller may read requests."""
    if m.AttentionFlag.CONFLICTING_REDELIVERY in attention:
        return True  # unresolved conflicts override every disposition (D-018)
    # Other attention flags never keep a handled, approved or declined item here.
    return handling_status == "open" and review_state not in _DISPOSITIONED


def select(
    rows: Iterable[InboxRow],
    view: str = "needs_review",
    filters: Sequence[Callable[[InboxRow], bool]] = (),
) -> list[InboxRow]:
    if view not in ("needs_review", "all"):
        raise ValueError(f"unknown view: {view}")
    shown = [row for row in rows if view == "all" or needs_review(*row)]
    return [row for row in shown if all(keep(row) for keep in filters)]


def needs_review_count(rows: Iterable[InboxRow]) -> int:
    return len(select(rows))
