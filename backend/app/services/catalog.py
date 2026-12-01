"""The yard's synthetic catalog, always read for one yard."""

from __future__ import annotations

import sqlite3

from app.core.contract import models as m


def load(db: sqlite3.Connection, yard_id: str) -> tuple[str, list[m.SkuSnapshot]]:
    """Catalog version and every SKU of the yard, ordered by code."""
    version = db.execute(
        "SELECT catalog_version FROM yards WHERE yard_id = ?", (yard_id,)
    ).fetchone()["catalog_version"]
    skus = [
        m.SkuSnapshot.model_validate_json(row["snapshot_json"])
        for row in db.execute(
            "SELECT snapshot_json FROM skus WHERE yard_id = ? ORDER BY code, sku_id", (yard_id,)
        )
    ]
    return version, skus
