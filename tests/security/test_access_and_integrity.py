"""Authentication stubs, yard isolation, permissions, read safety and immutability.

The credential mechanisms are development stand-ins (U-01, U-02): these tests cover the
contract's authorization order, not any production sign-in.
"""

import sqlite3
import uuid

import pytest
from starlette.testclient import TestClient

from app import cli
from app.core import config
from app.core.contract import models as m
from tests.support import (
    ADAPTER_A,
    ADAPTER_B,
    EMPLOYEE_A,
    EMPLOYEE_B,
    MAILBOX_A,
    YARD_A,
    YARD_B,
    Api,
    check_response,
    lines_of,
    mail,
    make_settings,
    operations,
)

IMPLEMENTED = {
    "getHealth",
    "ingestEmailEvent",
    "getCurrentUser",
    "listInbox",
    "getInboxCounts",
    "getCommunication",
    "downloadOriginal",
    "getRequest",
    "listRevisions",
    "getRevision",
    "searchSkus",
}
YARD_READS = sorted(
    IMPLEMENTED - {"getHealth", "ingestEmailEvent", "getCurrentUser"}
)
BY_ID = ["getCommunication", "downloadOriginal", "getRequest", "listRevisions", "getRevision"]


@pytest.fixture
def seeded(api):
    cid = api.deliver("normal.eml")["communication_id"]
    return api, {
        "communication_id": cid,
        "request_id": api.request_id(cid),
        "version": 1,
    }


def url(operation_id: str, yard: str, ids: dict) -> str:
    return operations()[operation_id][1].format(yard_id=yard, **ids)


def test_the_unimplemented_operations_are_exactly_these():
    assert set(operations()) - IMPLEMENTED == {
        "changeHandling",
        "createRequestManually",
        "editRequest",
        "decideRequest",
    }


def test_every_route_is_declared_by_the_contract(api):
    declared = {(method, path) for method, path, _ in operations().values()}
    served = {
        (method, route.path)
        for route in api.app.routes
        for method in route.methods - {"HEAD"}
    }
    assert served <= declared
    assert served == {operations()[name][:2] for name in IMPLEMENTED}


def test_unimplemented_operations_change_nothing(seeded):
    api, ids = seeded
    before = api.snapshot()
    for name in set(operations()) - IMPLEMENTED:
        method, template, _ = operations()[name]
        response = api.client.request(
            method,
            template.format(yard_id=YARD_A, **ids),
            headers={"Cookie": f"cc_session={EMPLOYEE_A}"},
            json={},
        )
        assert response.status_code == 404, name
    assert api.snapshot() == before


def test_health_needs_no_credentials(api):
    response = api.client.get("/api/v1/health")
    check_response("getHealth", response)
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("operation_id", [*YARD_READS, "getCurrentUser"])
@pytest.mark.parametrize("token", [None, "wrong-token-wrong-token", ADAPTER_A])
def test_employee_reads_require_an_employee_credential(seeded, operation_id, token):
    api, ids = seeded
    error = api.get(operation_id, token=token, expect=401, **ids)
    assert error["error"]["code"] == "unauthenticated"


def test_an_employee_token_is_not_an_adapter_token_and_the_attempt_is_logged(api):
    for token in (None, EMPLOYEE_A, "wrong-token-wrong-token"):
        api.deliver("normal.eml", expect=401, token=token or "")
    assert api.count("security_log") == 3
    assert api.count("communications") == api.count("quarantine") == 0


def test_an_adapter_cannot_deliver_into_another_yard(api):
    api.deliver("normal.eml", expect=422, token=ADAPTER_B, mailbox=MAILBOX_A)
    assert api.count("communications") == 0


@pytest.mark.parametrize("operation_id", YARD_READS)
def test_a_yard_the_employee_does_not_belong_to_is_not_found(seeded, operation_id):
    api, ids = seeded
    api.get(operation_id, token=EMPLOYEE_B, yard=YARD_A, expect=404, **ids)
    api.get(operation_id, yard=str(uuid.uuid4()), expect=404, **ids)


@pytest.mark.parametrize("operation_id", BY_ID)
def test_another_yards_ids_are_not_found(seeded, operation_id):
    api, ids = seeded
    api.get(operation_id, token=EMPLOYEE_B, yard=YARD_B, expect=404, **ids)


def test_another_yard_sees_nothing(seeded):
    api, ids = seeded
    theirs = {"token": EMPLOYEE_B, "yard": YARD_B}
    assert api.get("listInbox", **theirs)["items"] == []
    assert api.get("getInboxCounts", **theirs)["needs_review"] == 0
    assert [i["sku"]["code"] for i in api.get("searchSkus", **theirs)["items"]] == ["L2612"]
    line = lines_of(api.get("getRequest", request_id=ids["request_id"]))[0]
    preview = {"request_id": ids["request_id"], "line_id": line["line_id"]}
    api.get("searchSkus", params=preview, expect=404, **theirs)


@pytest.mark.parametrize(
    "operation_id", ["getCommunication", "downloadOriginal", "getRequest", "getRevision"]
)
def test_malformed_ids_are_rejected(api, operation_id):
    ids = {"communication_id": "1", "request_id": "1", "version": "x"}
    api.get(operation_id, expect=422, **ids)


@pytest.mark.parametrize(
    "params",
    [
        {"yard": "x"},
        {"limit": 0},
        {"limit": 101},
        {"view": "mine"},
        {"has_draft": "yes"},
        {"received_from": "2026-11-25"},
        {"cursor": "not-a-cursor"},
    ],
)
def test_undeclared_or_invalid_query_parameters_are_rejected(api, params):
    api.get("listInbox", params=params, expect=422)


def limited(tmp_path, *permissions) -> tuple[Api, dict]:
    full = Api(tmp_path)
    cid = full.deliver("normal.eml")["communication_id"]
    full.deliver("follow-up-reply.eml", received_at="2026-11-25T16:00:00Z")
    ids = {"communication_id": cid, "request_id": full.request_id(cid), "version": 1}
    principal = config.EmployeePrincipal(
        token="test-employee-token-limited",
        user_id=config.stable_id("user:limited"),
        display_name="Limited (Synthetic)",
        memberships={uuid.UUID(YARD_A): permissions},
    )
    return Api(tmp_path, employees=(principal,)), ids


def test_communication_read_alone_hides_drafts_and_originals(tmp_path):
    api, ids = limited(tmp_path, m.Permission.COMMUNICATION_READ)
    who = {"token": "test-employee-token-limited"}
    for operation_id in ("downloadOriginal", "getRequest", "getRevision", "searchSkus"):
        api.get(operation_id, expect=403, **who, **ids)

    detail = api.get("getCommunication", **who, **ids)
    (entry,) = detail["status"]["related_messages"]
    assert entry["request_id"] is None and entry["review_state"] is None
    assert entry["has_conflicting_redelivery"] is False
    items = api.get("listInbox", **who)["items"]
    assert len(items) == 2 and all(item["request"] is None for item in items)
    counts = api.get("getInboxCounts", **who)
    assert counts["needs_review"] == 2 and counts["drafts"] is None
    for params in ({"review_state": "draft_ready"}, {"has_draft": "true"}):
        api.get("listInbox", params=params, expect=403, **who)


def test_request_read_alone_hides_linked_messages(tmp_path):
    api, ids = limited(tmp_path, m.Permission.REQUEST_READ)
    who = {"token": "test-employee-token-limited"}
    assert api.get("getRequest", **who, **ids)["related_messages"] == []
    api.get("getCommunication", expect=403, **who, **ids)
    api.get("listInbox", expect=403, **who)


def test_a_client_that_is_not_loopback_is_refused(tmp_path):
    api = Api(tmp_path)
    outside = TestClient(api.app, client=("203.0.113.9", 50000))
    for path, headers in (
        ("/api/v1/health", {}),
        ("/api/v1/me", {"Cookie": f"cc_session={EMPLOYEE_A}"}),
    ):
        assert outside.get(path, headers=headers).status_code == 403
    response = outside.post(
        "/api/v1/inbound/events", headers={"Authorization": f"Bearer {ADAPTER_A}"}
    )
    assert response.status_code == 403


def test_reading_changes_no_business_state(seeded):
    api, ids = seeded
    api.deliver("conflict-redelivery.eml", "synthetic-source-1", expect=409)
    before = api.snapshot(exclude=("audit_events",))
    audits = api.count("audit_events")
    for operation_id in [*YARD_READS, "getCurrentUser"]:
        api.get(operation_id, **ids)
    assert api.snapshot(exclude=("audit_events",)) == before
    assert api.count("audit_events") == audits + 1  # the download, and nothing else


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE originals SET content = x'00'",
        "DELETE FROM originals",
        "UPDATE communications SET record_json = '{}'",
        "DELETE FROM communications",
        "UPDATE revisions SET content_json = '{}'",
        "DELETE FROM revisions",
        "UPDATE quarantine SET content = x'00'",
        "DELETE FROM quarantine",
        "UPDATE extraction_runs SET record_json = '{}'",
        "DELETE FROM audit_events",
        "DELETE FROM delivery_attempts",
        "UPDATE communication_status SET has_conflicting_redelivery = 0",
    ],
)
def test_storage_refuses_to_rewrite_evidence(seeded, statement):
    api, _ = seeded
    api.deliver("conflict-redelivery.eml", "synthetic-source-1", expect=409)
    before = api.snapshot()
    with pytest.raises(sqlite3.IntegrityError):
        with api.database.write() as db:
            db.execute(statement)
    assert api.snapshot() == before


def test_raw_model_output_and_quarantined_content_are_never_served(seeded):
    api, ids = seeded
    refused = mail("SYNTHETIC-QUARANTINE-MARKER 5 sheets 7/16 OSB.")
    api.deliver(refused, "synthetic-source-1", expect=409)
    cookie = {"Cookie": f"cc_session={EMPLOYEE_A}"}
    for operation_id in YARD_READS:
        text = api.client.get(url(operation_id, YARD_A, ids), headers=cookie).text
        assert "SYNTHETIC-QUARANTINE-MARKER" not in text
        assert "raw_output" not in text


def test_the_senders_filename_never_names_a_download(api):
    cid = api.deliver("attachment.eml")["communication_id"]
    download = api.get("downloadOriginal", communication_id=cid)
    assert "takeoff" not in download.headers["content-disposition"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment": "production"},
        {"environment": "staging"},
    ],
)
def test_only_the_development_environment_loads(tmp_path, overrides):
    with pytest.raises(config.ConfigError):
        make_settings(tmp_path, **overrides)


def test_weak_or_shared_tokens_are_refused(tmp_path):
    yard = uuid.UUID(YARD_A)
    for tokens in (("short", "another-long-enough-token"), ("same-token-used-twice",) * 2):
        adapters = tuple(config.AdapterCredential(t, yard, uuid.uuid4()) for t in tokens)
        with pytest.raises(config.ConfigError):
            make_settings(tmp_path, adapters=adapters)


def test_development_tokens_are_generated_not_committed():
    first, second = config.development_settings({}), config.development_settings({})
    assert first.adapters[0].token != second.adapters[0].token
    assert first.employees[0].token != second.employees[0].token
    assert first.allowed_clients == ("127.0.0.1", "::1")
    with pytest.raises(config.ConfigError):
        config.development_settings({"APP_ENV": "production"})


def test_the_server_binds_loopback_only():
    with pytest.raises(SystemExit):
        cli.main(["serve", "--host", "0.0.0.0"])
