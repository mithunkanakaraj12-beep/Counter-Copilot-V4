"""The committed synthetic yard fixture. It is the only catalog source (U-19 is open)."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.contract import REPOSITORY

YARD_FILE = REPOSITORY / "tests" / "fixtures" / "synthetic_yard.json"


def yards(path: Path = YARD_FILE) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("fixture_type") != "synthetic_only":
        raise ValueError("only a synthetic_only fixture may be loaded")
    return data["yards"]
