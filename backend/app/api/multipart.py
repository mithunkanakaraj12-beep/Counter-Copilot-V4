"""The intake body, read into memory with hard limits.

Nothing is spooled to disk: an over-limit submission must leave nothing stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import Request

from app.core import errors

# openapi.yaml: x-max-body-bytes.
MAX_BODY_BYTES = 26_000_000
MAX_PARTS = 8


class Malformed(Exception):
    pass


@dataclass
class Part:
    headers: dict[str, bytes] = field(default_factory=dict)
    data: bytearray = field(default_factory=bytearray)

    @property
    def name(self) -> str | None:
        _, options = parse_options_header(self.headers.get("content-disposition", b""))
        name = options.get(b"name")
        return None if name is None else name.decode("latin-1")

    @property
    def content_type(self) -> str:
        value, _ = parse_options_header(self.headers.get("content-type", b""))
        return value.decode("latin-1").lower()


async def read_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise errors.too_large()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise errors.too_large()
    return bytes(body)


def boundary(request: Request) -> bytes | None:
    kind, options = parse_options_header(request.headers.get("content-type", ""))
    return options.get(b"boundary") if kind.lower() == b"multipart/form-data" else None


def split(body: bytes, marker: bytes) -> list[Part]:
    parts: list[Part] = []
    header = [bytearray(), bytearray()]
    complete = []

    def part_begin():
        if len(parts) >= MAX_PARTS:
            raise Malformed("too many parts")
        parts.append(Part())

    def header_end():
        parts[-1].headers[header[0].decode("latin-1").lower()] = bytes(header[1])
        header[0].clear()
        header[1].clear()

    callbacks = {
        "on_part_begin": part_begin,
        "on_header_field": lambda data, a, b: header[0].extend(data[a:b]),
        "on_header_value": lambda data, a, b: header[1].extend(data[a:b]),
        "on_header_end": header_end,
        "on_part_data": lambda data, a, b: parts[-1].data.extend(data[a:b]),
        "on_end": lambda: complete.append(True),
    }
    try:
        parser = MultipartParser(marker, callbacks)
        parser.write(body)
        parser.finalize()
    except (FormParserError, ValueError) as error:
        raise Malformed("unreadable multipart body") from error
    if not complete:
        raise Malformed("incomplete multipart body")
    return parts
