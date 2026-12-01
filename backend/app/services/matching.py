"""Which catalog SKUs to show beside a line. Nothing here selects one.

The comparison itself is the contract's ``reference/comparison.py``. The contract leaves
candidate finding and ranking unspecified, so this is the Phase 1 rule, kept deliberately
plain (``retrieval-1``):

* only active SKUs of the request's yard;
* a SKU is shown when the line's written product or dimensions equal the SKU's (a dimension
  with an unwritten unit may be equal but unconfirmed), and neither of those two conflicts;
* other differences (species, grade, treatment, unit) do not hide a SKU; they are shown;
* order: fewest differences, then most matches, then compatible unit, then code.
"""

from __future__ import annotations

from app.core.contract import comparison
from app.core.contract import models as m

RETRIEVAL_VERSION = "retrieval-1"

_ANCHORS = ("product", "dimensions")
_EQUAL = (
    m.MatchOutcome.EXACT_MATCH,
    m.MatchOutcome.SYNONYM_MATCH,
    m.MatchOutcome.UNIT_UNCONFIRMED_EQUAL,
)


def candidates(line: m.MaterialLine, skus: list[m.SkuSnapshot]) -> list[m.CatalogCandidate]:
    found = []
    for sku in skus:
        if not sku.active:
            continue
        preview = comparison.preview(line, sku)
        outcomes = {item.attribute: item.outcome for item in preview.attribute_evidence}
        anchors = [outcomes.get(name) for name in _ANCHORS]
        if not any(o in _EQUAL for o in anchors):
            continue
        if any(o in m.MISMATCH_OUTCOMES for o in anchors):
            continue
        differences = sum(o in m.MISMATCH_OUTCOMES for o in outcomes.values())
        matches = sum(o in _EQUAL for o in outcomes.values())
        unit_differs = preview.unit_check.status == "different_unit"
        found.append(((differences, -matches, unit_differs, sku.code, str(sku.sku_id)), sku, preview))
    found.sort(key=lambda item: item[0])
    return [
        m.CatalogCandidate(
            rank=rank,
            sku=sku,
            attribute_evidence=preview.attribute_evidence,
            unit_check=preview.unit_check,
        )
        for rank, (_, sku, preview) in enumerate(found[: m.Limits.CANDIDATES], start=1)
    ]


def match_result(
    line: m.MaterialLine, catalog_version: str, skus: list[m.SkuSnapshot]
) -> m.MatchResult:
    shown = candidates(line, skus)
    status = (
        "no_candidate"
        if not shown
        else "single_candidate"
        if len(shown) == 1
        else "multiple_candidates"
    )
    return m.MatchResult(
        status=status,
        catalog_version=catalog_version,
        matcher_version=comparison.MATCHER_VERSION,
        candidates=shown,
        selection=None,  # only an employee selects, even a sole candidate
        last_cleared_selection=None,
    )
