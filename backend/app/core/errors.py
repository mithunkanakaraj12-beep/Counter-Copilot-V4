"""Errors in the contract's ``ErrorResponse`` shape.

Messages are fixed text: they never repeat source content or credentials.
"""

from __future__ import annotations

import uuid

from app.core.contract import models as m


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: m.ErrorCode,
        message: str,
        details: list[m.ErrorDetail] | None = None,
    ):
        if code not in m.ERROR_STATUS[status]:
            raise ValueError(f"{code} is not a {status} error")
        super().__init__(code.value)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or []
        self.trace_id = uuid.uuid4()

    def body(self) -> m.ErrorResponse:
        return m.ErrorResponse(
            error=m.ErrorBody(
                code=self.code,
                message=self.message,
                details=self.details,
                blockers=[],
                current_version=None,
                current_state=None,
                changed_by=None,
                changed_at=None,
                retry_after_seconds=None,
                trace_id=self.trace_id,
            )
        )


def unauthenticated() -> ApiError:
    return ApiError(401, m.ErrorCode.UNAUTHENTICATED, "Missing or invalid credentials.")


def forbidden() -> ApiError:
    return ApiError(403, m.ErrorCode.FORBIDDEN, "Your permissions do not allow this.")


def not_found() -> ApiError:
    return ApiError(404, m.ErrorCode.NOT_FOUND, "Not found.")


def invalid(message: str, location: str = "", detail: str | None = None) -> ApiError:
    details = [m.ErrorDetail(location=location, message=detail or message)] if location else []
    return ApiError(422, m.ErrorCode.VALIDATION_FAILED, message, details)


def too_large(message: str = "The submission is over an approved limit. Nothing was stored."):
    return ApiError(413, m.ErrorCode.PAYLOAD_TOO_LARGE, message)


def unsupported_media_type(message: str = "Unsupported media type.") -> ApiError:
    return ApiError(415, m.ErrorCode.UNSUPPORTED_MEDIA_TYPE, message)


def unavailable() -> ApiError:
    return ApiError(
        503, m.ErrorCode.TEMPORARILY_UNAVAILABLE, "Temporarily unavailable. Try again."
    )
