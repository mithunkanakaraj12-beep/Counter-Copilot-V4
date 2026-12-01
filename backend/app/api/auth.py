"""Development stand-ins for the two credentials in the OpenAPI document.

``Authorization: Bearer`` for adapters (U-02) and the ``cc_session`` cookie for employees
(U-01) are the contract's proposals. Both mechanisms are undecided; these stubs compare a
local development token and exist only in the development environment.

Authorization follows section 14: authentication, then yard membership (404), then
permission (403). Resource ownership is enforced by yard-scoped queries.
"""

from __future__ import annotations

import hmac
import uuid

from starlette.requests import Request

from app.core import errors
from app.core.config import AdapterCredential, EmployeePrincipal, Settings
from app.core.contract import models as m

SESSION_COOKIE = "cc_session"


def _matches(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def adapter(settings: Settings, request: Request) -> AdapterCredential:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token:
        for credential in settings.adapters:
            if _matches(token, credential.token):
                return credential
    raise errors.unauthenticated()


def employee(settings: Settings, request: Request) -> EmployeePrincipal:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        for principal in settings.employees:
            if _matches(token, principal.token):
                return principal
    raise errors.unauthenticated()


def yard_permissions(
    principal: EmployeePrincipal, yard_id: str, required: m.Permission
) -> tuple[str, frozenset[m.Permission]]:
    try:
        yard = uuid.UUID(yard_id)
    except ValueError as error:
        raise errors.invalid("yard_id must be a UUID.") from error
    if yard not in principal.memberships:
        raise errors.not_found()
    granted = frozenset(principal.memberships[yard])
    if required not in granted:
        raise errors.forbidden()
    return str(yard), granted
