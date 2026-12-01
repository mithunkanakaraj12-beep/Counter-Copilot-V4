"""Query parameters, validated against the contract's own operation definitions."""

from __future__ import annotations

import uuid
from datetime import datetime

from starlette.requests import Request

from app.core import errors
from app.core.contract import contract_api

OPERATIONS = {op.operation_id: op for op in contract_api.OPERATIONS}


def _convert(name: str, text: str, schema: dict):
    problem = errors.invalid(f"Invalid query parameter: {name}.")
    kind = schema["type"]
    if kind == "integer":
        if not (text.isascii() and text.isdigit()) or len(text) > 9:
            raise problem
        number = int(text)
        if not schema.get("minimum", number) <= number <= schema.get("maximum", number):
            raise problem
        return number
    if kind == "boolean":
        if text not in ("true", "false"):
            raise problem
        return text == "true"
    if "enum" in schema and text not in schema["enum"]:
        raise problem
    if len(text) > schema.get("maxLength", len(text)):
        raise problem
    try:
        if schema.get("format") == "uuid":
            return str(uuid.UUID(text))
        if schema.get("format") == "date-time":
            value = datetime.fromisoformat(text.upper())
            if value.tzinfo is None or "T" not in text.upper():
                raise problem
            return value
    except ValueError as error:
        raise problem from error
    return text


def parse(request: Request, operation_id: str) -> dict:
    """Declared parameters only, each at most once. Defaults come from the definition."""
    declared = {p["name"]: p["schema"] for p in OPERATIONS[operation_id].query}
    result = {name: s["default"] for name, s in declared.items() if "default" in s}
    seen = set()
    for name, text in request.query_params.multi_items():
        if name not in declared or name in seen:
            raise errors.invalid("Unknown or repeated query parameter.")
        seen.add(name)
        result[name] = _convert(name, text, declared[name])
    return result
