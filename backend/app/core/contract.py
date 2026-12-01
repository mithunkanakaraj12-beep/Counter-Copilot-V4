"""The one place that imports the frozen v0.1 contract code.

``contracts/v0_1`` is read, never copied or changed: its Pydantic models and reference
functions are the backend's domain model and deterministic rules. Its modules import each
other by top-level name, so the directory goes on the import path.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[3]
CONTRACT_DIR = REPOSITORY / "contracts" / "v0_1"

if str(CONTRACT_DIR) not in sys.path:
    sys.path.append(str(CONTRACT_DIR))

import api as contract_api  # noqa: E402  (contracts/v0_1/api.py, the operation list)
import models  # noqa: E402
from reference import (  # noqa: E402
    comparison,
    decisions,
    email_derivation,
    grounding,
    history,
    inbox,
    lexicon,
    values,
)

__all__ = [
    "CONTRACT_DIR",
    "REPOSITORY",
    "comparison",
    "contract_api",
    "decisions",
    "email_derivation",
    "grounding",
    "history",
    "inbox",
    "lexicon",
    "models",
    "values",
]
