"""Shared helpers. All names, addresses and messages are synthetic.

``Api`` calls operations by their ``operationId``: the path comes from the frozen OpenAPI
document and every response is checked against it, so a test cannot pass on a route or a
body the contract does not declare.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from starlette.testclient import TestClient

from app.api.app import create_app
from app.cli import event_for, multipart_body
from app.core import config, synthetic
from app.core.contract import CONTRACT_DIR, REPOSITORY

FIXTURES = REPOSITORY / "tests" / "fixtures" / "emails"
YARD_A, YARD_B = (yard["yard_id"] for yard in synthetic.yards())
MAILBOX_A, MAILBOX_B = (yard["mailboxes"][0] for yard in synthetic.yards())

ADAPTER_A = "test-adapter-token-yard-a"
ADAPTER_B = "test-adapter-token-yard-b"
EMPLOYEE_A = "test-employee-token-yard-a"
EMPLOYEE_B = "test-employee-token-yard-b"
RECEIVED = "2026-11-25T15:00:00Z"


@functools.cache
def spec() -> dict:
    return yaml.safe_load((CONTRACT_DIR / "openapi.yaml").read_text(encoding="utf-8"))


@functools.cache
def operations() -> dict[str, tuple[str, str, dict]]:
    """operationId -> (method, path template, operation)."""
    return {
        operation["operationId"]: (method.upper(), path, operation)
        for path, methods in spec()["paths"].items()
        for method, operation in methods.items()
    }


def check_schema(component: str, data) -> None:
    check_against({"$ref": f"#/components/schemas/{component}"}, data)


def check_against(schema: dict, data) -> None:
    document = {**schema, "components": spec()["components"]}
    Draft202012Validator(document, format_checker=FormatChecker()).validate(data)


def check_response(operation_id: str, response) -> None:
    declared = operations()[operation_id][2]["responses"]
    status = str(response.status_code)
    assert status in declared, f"{operation_id} does not declare {status}: {response.text}"
    content = declared[status].get("content", {})
    kind = response.headers["content-type"].split(";")[0]
    assert kind in content, f"{operation_id} {status} does not declare {kind}"
    if kind == "application/json":
        check_against(content[kind]["schema"], response.json())


def make_settings(directory: Path, **overrides) -> config.Settings:
    def employee(token, user, yard, permissions):
        return config.EmployeePrincipal(
            token=token,
            user_id=config.stable_id(user),
            display_name=f"{user} (Synthetic)",
            memberships={yard: permissions},
        )

    values = {
        "environment": "development",
        "database_path": directory / "test.sqlite3",
        "adapters": (
            config.AdapterCredential(ADAPTER_A, YARD_A, config.stable_id("integration:a")),
            config.AdapterCredential(ADAPTER_B, YARD_B, config.stable_id("integration:b")),
        ),
        "employees": (
            employee(EMPLOYEE_A, "user:a", _uuid(YARD_A), config.STUB_PERMISSIONS),
            employee(EMPLOYEE_B, "user:b", _uuid(YARD_B), config.STUB_PERMISSIONS),
        ),
        "isolate_parser": False,
        "allowed_clients": ("testclient",),
    }
    values.update(overrides)
    return config.Settings(**values)


def _uuid(text: str):
    import uuid

    return uuid.UUID(text)


def mail(
    body: str,
    *,
    subject: str = "Quote please",
    message_id: str | None = None,
    in_reply_to: str | None = None,
    sender: str = "Jordan Reed (Synthetic) <jordan.reed@example.test>",
    to: str = MAILBOX_A,
) -> bytes:
    headers = [f"From: {sender}", f"To: {to}", f"Subject: {subject}"]
    if message_id:
        headers.append(f"Message-ID: <{message_id}>")
    if in_reply_to:
        headers.append(f"In-Reply-To: <{in_reply_to}>")
    headers += ["MIME-Version: 1.0", 'Content-Type: text/plain; charset="utf-8"']
    text = "\r\n".join([*headers, "", *body.split("\n"), ""])
    return text.encode("utf-8")


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class Api:
    def __init__(self, directory: Path, extractor=None, parser=None, **overrides):
        self.settings = make_settings(directory, **overrides)
        self.app = create_app(self.settings, extractor, parser)
        self.database = self.app.state.database
        self.processor = self.app.state.processor
        self.client = TestClient(self.app)
        self._deliveries = 0

    # -- intake -------------------------------------------------------------

    def post_intake(self, body: bytes, content_type: str, token: str | None = ADAPTER_A):
        headers = {"Content-Type": content_type}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        response = self.client.post("/api/v1/inbound/events", content=body, headers=headers)
        check_response("ingestEmailEvent", response)
        return response

    def deliver(
        self,
        source: bytes | str,
        message_id: str | None = None,
        *,
        expect: int = 202,
        token: str = ADAPTER_A,
        mailbox: str = MAILBOX_A,
        received_at: str = RECEIVED,
        thread_id: str | None = None,
        changes: dict | None = None,
    ) -> dict:
        """``source`` is raw bytes or the name of a fixture file."""
        raw = fixture(source) if isinstance(source, str) else source
        self._deliveries += 1
        event = event_for(
            raw,
            message_id or f"synthetic-source-{self._deliveries}",
            mailbox,
            received_at,
            thread_id,
        )
        event.update(changes or {})
        content_type, body = multipart_body(event, raw)
        response = self.post_intake(body, content_type, token)
        assert response.status_code == expect, response.text
        return response.json()

    # -- employee -----------------------------------------------------------

    def get(
        self,
        operation_id: str,
        *,
        expect: int = 200,
        token: str | None = EMPLOYEE_A,
        yard: str = YARD_A,
        params: dict | None = None,
        **path,
    ):
        method, template, _ = operations()[operation_id]
        assert method == "GET"
        url = template.format(yard_id=yard, **path)
        headers = {} if token is None else {"Cookie": f"cc_session={token}"}
        response = self.client.get(url, headers=headers, params=params)
        check_response(operation_id, response)
        assert response.status_code == expect, response.text
        if response.headers["content-type"].startswith("application/json"):
            return response.json()
        return response

    def communication(self, communication_id: str, **kwargs) -> dict:
        return self.get("getCommunication", communication_id=communication_id, **kwargs)

    def request_id(self, communication_id: str) -> str:
        found = self.communication(communication_id)["status"]["origin_request_id"]
        assert found, "no draft was created"
        return found

    def draft(self, communication_id: str) -> dict:
        return self.get("getRequest", request_id=self.request_id(communication_id))

    def inbox(self, **params) -> list[dict]:
        return self.get("listInbox", params={"limit": 100, **params})["items"]

    def counts(self) -> dict:
        return self.get("getInboxCounts")

    def item(self, communication_id: str, view: str = "all") -> dict:
        return next(
            i for i in self.inbox(view=view) if i["communication_id"] == communication_id
        )

    # -- storage ------------------------------------------------------------

    def rows(self, sql: str, *values) -> list[dict]:
        with self.database.read() as db:
            return [dict(row) for row in db.execute(sql, values)]

    def count(self, table: str) -> int:
        return self.rows(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]

    def snapshot(self, exclude: tuple[str, ...] = ()) -> str:
        tables = [
            r["name"]
            for r in self.rows(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        return json.dumps(
            {
                t: sorted(map(repr, self.rows(f"SELECT * FROM {t}")))
                for t in tables
                if t not in exclude
            }
        )


def lines_of(draft: dict) -> list[dict]:
    return draft["content"]["lines"]


def codes(items: list[dict]) -> list[str]:
    return sorted(item["code"] for item in items)
