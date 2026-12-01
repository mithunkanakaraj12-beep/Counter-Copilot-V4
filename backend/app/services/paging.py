"""Opaque cursors, bound to the yard and the filters that produced them."""

from __future__ import annotations

import base64
import hashlib
import json

from app.core import errors


def _digest(scope: list) -> str:
    return hashlib.sha256(json.dumps(scope, sort_keys=True, default=str).encode()).hexdigest()


def encode(key: list, scope: list) -> str:
    payload = json.dumps({"s": _digest(scope), "k": key}).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def decode(cursor: str | None, scope: list, shape: tuple[type, ...]) -> list | None:
    """The position to continue after, or None without a cursor.

    ``shape`` is the type of each key part."""
    if cursor is None:
        return None
    problem = errors.invalid("This cursor does not belong to this query.")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        key = data["k"]
        if data["s"] != _digest(scope) or not isinstance(key, list):
            raise problem
        if [type(part) for part in key] != list(shape):
            raise problem
    except (ValueError, KeyError, TypeError) as error:
        raise problem from error
    return key
