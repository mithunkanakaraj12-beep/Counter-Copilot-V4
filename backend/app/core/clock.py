"""UTC time and identifiers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone


def now() -> datetime:
    return datetime.now(timezone.utc)


def text(value: datetime) -> str:
    """Fixed-width RFC 3339, so stored timestamps also sort correctly as strings."""
    utc = value.astimezone(timezone.utc).replace(tzinfo=None)
    return utc.isoformat(timespec="microseconds") + "Z"  # years keep four digits


def new_id() -> str:
    return str(uuid.uuid4())
