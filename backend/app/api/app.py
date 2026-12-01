"""Starlette application for the Phase 1 operations.

Implemented: health, intake, current user, inbox and counts, communication, original,
request, revisions and SKU search. Edits, decisions, handling and manual drafts are not
implemented; their paths answer 404.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
import uuid

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from app.api import auth, multipart, query
from app.core import errors
from app.core.config import Settings
from app.core.contract import models as m
from app.db import records
from app.db.database import Database
from app.extraction.base import Extractor
from app.extraction.rules import RulesExtractor
from app.services import parsing, views
from app.services.intake import IntakeService, Parser
from app.services.processing import Processor

log = logging.getLogger("counter_copilot.api")

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
YARD = "/api/v1/yards/{yard_id}"
P = m.Permission


def _json(model, status: int = 200, background: BackgroundTask | None = None) -> Response:
    return Response(
        model.model_dump_json(),
        status_code=status,
        media_type="application/json",
        headers=dict(_HEADERS),
        background=background,
    )


def _error(error: errors.ApiError) -> Response:
    return _json(error.body(), error.status)


def _guarded(handler):
    """Every failure leaves as an ErrorResponse; logs never carry source content."""

    @functools.wraps(handler)
    async def wrapper(request: Request) -> Response:
        try:
            return await handler(request)
        except errors.ApiError as error:
            return _error(error)
        except sqlite3.OperationalError as error:  # for example, the database is locked
            failure = errors.unavailable()
            log.error("database unavailable (%s) %s", type(error).__name__, failure.trace_id)
            return _error(failure)
        except Exception as error:
            failure = errors.unavailable()
            log.error("request failed (%s) %s", type(error).__name__, failure.trace_id)
            return _error(failure)

    return wrapper


class LoopbackOnly:
    """The development stubs must never be reachable from another machine."""

    def __init__(self, app, allowed: tuple[str, ...]):
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            client = scope.get("client")
            if not client or client[0] not in self.allowed:
                await _error(errors.forbidden())(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    settings: Settings,
    extractor: Extractor | None = None,
    parser: Parser | None = None,
) -> Starlette:
    database = Database(settings.database_path)
    database.initialize()
    database.seed_synthetic_catalog()
    if parser is None:
        parser = parsing.parse_isolated if settings.isolate_parser else parsing.parse_inline
    intake = IntakeService(database, parser)
    processor = Processor(
        database, extractor or RulesExtractor(), settings.draft_for_uncertain
    )

    def read(function, *args):
        with database.read() as db:
            return function(db, *args)

    def employee_route(permission: m.Permission, operation_id: str):
        """Authentication, membership, permission and query checks, in that order."""

        def decorate(handler):
            @_guarded
            async def endpoint(request: Request) -> Response:
                principal = auth.employee(settings, request)
                yard, granted = auth.yard_permissions(
                    principal, request.path_params["yard_id"], permission
                )
                params = query.parse(request, operation_id)
                return await run_in_threadpool(handler, request, yard, granted, params)

            return endpoint

        return decorate

    def path_id(request: Request, name: str) -> str:
        try:
            return str(uuid.UUID(request.path_params[name]))
        except ValueError as error:
            raise errors.invalid(f"{name} must be a UUID.") from error

    # -- public and integration --------------------------------------------

    @_guarded
    async def health(request: Request) -> Response:
        await run_in_threadpool(read, lambda db: db.execute("SELECT 1 FROM yards").fetchone())
        return _json(m.Health(status="ok"))

    @_guarded
    async def inbound(request: Request) -> Response:
        try:
            credential = auth.adapter(settings, request)
        except errors.ApiError as error:

            def log_attempt():
                with database.write() as db:
                    records.security_log(db, "inbound_events", error.trace_id)

            await run_in_threadpool(log_attempt)
            raise
        body = await multipart.read_body(request)
        marker = multipart.boundary(request)
        trace_id = uuid.uuid4()

        async def refuse(error, raw, metadata, is_email):
            await run_in_threadpool(
                functools.partial(
                    intake.reject, credential, error, raw, metadata, trace_id, is_email=is_email
                )
            )

        if marker is None:
            error = errors.unsupported_media_type("Send multipart/form-data.")
            await refuse(error, body, None, False)
        try:
            parts = multipart.split(body, marker)
        except multipart.Malformed:
            await refuse(errors.invalid("The multipart body is not readable."), body, None, False)
        named = {part.name: part for part in parts}
        metadata, original = named.get("metadata"), named.get("original")
        metadata_bytes = None if metadata is None else bytes(metadata.data)
        raw = None if original is None else bytes(original.data)
        if metadata_bytes is not None and len(metadata_bytes) > m.Limits.JSON_BYTES:
            raise errors.too_large()
        if len(parts) != 2 or metadata is None or original is None:
            await refuse(
                errors.invalid("Send exactly the parts 'metadata' and 'original'."),
                body if raw is None else raw,
                metadata_bytes,
                raw is not None,
            )
        if (metadata.content_type, original.content_type) != (
            "application/json",
            "message/rfc822",
        ):
            error = errors.unsupported_media_type(
                "'metadata' is application/json and 'original' is message/rfc822."
            )
            await refuse(error, raw, metadata_bytes, True)
        accepted = await run_in_threadpool(
            intake.ingest, credential, metadata_bytes, raw, trace_id
        )
        task = None
        if settings.auto_process and accepted.status == 202:
            task = BackgroundTask(processor.process_all)
        return _json(accepted.body, accepted.status, task)

    # -- employee -----------------------------------------------------------

    @_guarded
    async def current_user(request: Request) -> Response:
        principal = auth.employee(settings, request)
        query.parse(request, "getCurrentUser")

        def load(db):
            memberships = []
            for yard_id, permissions in principal.memberships.items():
                yard = db.execute(
                    "SELECT name, timezone FROM yards WHERE yard_id = ?", (str(yard_id),)
                ).fetchone()
                memberships.append(
                    {
                        "yard_id": str(yard_id),
                        "yard_name": yard["name"],
                        "timezone": yard["timezone"],
                        "permissions": [p.value for p in permissions],
                    }
                )
            return records.build(
                m.CurrentUser,
                {
                    "user_id": str(principal.user_id),
                    "display_name": principal.display_name,
                    "memberships": memberships,
                    "csrf_token": principal.csrf_token,
                },
            )

        return _json(await run_in_threadpool(read, load))

    @employee_route(P.COMMUNICATION_READ, "listInbox")
    def list_inbox(request, yard, granted, params):
        cursor, limit = params.pop("cursor", None), params.pop("limit")
        can_read = P.REQUEST_READ in granted
        if not can_read and {"review_state", "has_draft"} & params.keys():
            raise errors.forbidden()
        return _json(
            read(views.inbox_page, yard, views.InboxQuery(**params), cursor, limit, can_read)
        )

    @employee_route(P.COMMUNICATION_READ, "getInboxCounts")
    def counts(request, yard, granted, params):
        return _json(read(views.inbox_counts, yard, P.REQUEST_READ in granted))

    @employee_route(P.COMMUNICATION_READ, "getCommunication")
    def communication(request, yard, granted, params):
        return _json(
            read(
                views.communication_detail,
                yard,
                path_id(request, "communication_id"),
                P.REQUEST_READ in granted,
            )
        )

    @employee_route(P.COMMUNICATION_READ_ORIGINAL, "downloadOriginal")
    def download(request, yard, granted, params):
        communication_id = path_id(request, "communication_id")
        principal = auth.employee(settings, request)
        with database.write() as db:
            content = views.original(db, yard, communication_id)
            records.audit(
                db,
                yard,
                m.AuditAction.ORIGINAL_DOWNLOADED,
                actor_type="employee",
                actor_id=str(principal.user_id),
                entity_type="communication",
                entity_id=communication_id,
                auth_method="development_session_token",
                permission=P.COMMUNICATION_READ_ORIGINAL,
            )
        name = f"communication-{communication_id}.eml"  # server-chosen, never the sender's
        return Response(
            content,
            media_type="message/rfc822",
            headers={**_HEADERS, "Content-Disposition": f'attachment; filename="{name}"'},
        )

    @employee_route(P.REQUEST_READ, "getRequest")
    def get_request(request, yard, granted, params):
        return _json(
            read(
                views.request_detail,
                yard,
                path_id(request, "request_id"),
                P.COMMUNICATION_READ in granted,
            )
        )

    @employee_route(P.REQUEST_READ, "listRevisions")
    def revisions(request, yard, granted, params):
        return _json(
            read(
                views.revision_page,
                yard,
                path_id(request, "request_id"),
                params.get("cursor"),
                params["limit"],
            )
        )

    @employee_route(P.REQUEST_READ, "getRevision")
    def revision(request, yard, granted, params):
        text = request.path_params["version"]
        if not (text.isascii() and text.isdigit() and len(text) <= 9 and int(text) >= 1):
            raise errors.invalid("version must be a positive integer.")
        return _json(
            read(views.revision_detail, yard, path_id(request, "request_id"), int(text))
        )

    @employee_route(P.CATALOG_READ, "searchSkus")
    def skus(request, yard, granted, params):
        cursor, limit = params.pop("cursor", None), params.pop("limit")
        request_id, line_id = params.pop("request_id", None), params.pop("line_id", None)
        if (request_id is None) != (line_id is None):
            raise errors.invalid("Send request_id and line_id together.")
        preview_of = None
        if request_id is not None:
            if P.REQUEST_READ not in granted:
                raise errors.forbidden()
            preview_of = (request_id, line_id)
        return _json(read(views.sku_page, yard, params, preview_of, cursor, limit))

    routes = [
        Route("/api/v1/health", health, methods=["GET"]),
        Route("/api/v1/inbound/events", inbound, methods=["POST"]),
        Route("/api/v1/me", current_user, methods=["GET"]),
        Route(YARD + "/inbox", list_inbox, methods=["GET"]),
        Route(YARD + "/inbox/counts", counts, methods=["GET"]),
        Route(YARD + "/communications/{communication_id}", communication, methods=["GET"]),
        Route(
            YARD + "/communications/{communication_id}/original", download, methods=["GET"]
        ),
        Route(YARD + "/requests/{request_id}", get_request, methods=["GET"]),
        Route(YARD + "/requests/{request_id}/revisions", revisions, methods=["GET"]),
        Route(
            YARD + "/requests/{request_id}/revisions/{version}", revision, methods=["GET"]
        ),
        Route(YARD + "/skus", skus, methods=["GET"]),
    ]

    async def unknown_route(request: Request, error: HTTPException) -> Response:
        return _error(errors.not_found())

    app = Starlette(routes=routes, exception_handlers={404: unknown_route, 405: unknown_route})
    app.router.redirect_slashes = False
    app.state.database = database
    app.state.processor = processor
    app.state.intake = intake
    app.add_middleware(LoopbackOnly, allowed=settings.allowed_clients)
    return app
