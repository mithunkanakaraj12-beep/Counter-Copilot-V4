"""Malformed, oversized and failing inputs. Nothing is lost, merged or invented."""

import json

import pytest

from app.cli import event_for, multipart_body
from app.core.contract import models as m
from app.extraction.base import ExtractorTimeout, ExtractorUnavailable
from app.extraction.rules import RulesExtractor
from app.services import parsing
from tests.support import MAILBOX_A, Api, codes, fixture, lines_of, mail


def nothing_accepted(api) -> bool:
    return not any(api.count(t) for t in ("communications", "originals", "requests"))


@pytest.mark.parametrize(
    "changes",
    [
        {"external_message_id": ""},
        {"channel": "sms"},
        {"received_at": "yesterday"},
        {"unexpected": "key"},
        {"yard_id": "3c6a60ea-7f9f-5bd0-a3e6-2fd795dfacd5"},
        {"envelope_recipients": []},
    ],
)
def test_invalid_metadata_is_quarantined(api, changes):
    refused = api.deliver("normal.eml", expect=422, changes=changes)
    assert refused["error"]["code"] == "validation_failed"
    assert nothing_accepted(api)
    assert api.count("quarantine") == 1


def test_hash_mismatch_is_quarantined(api):
    refused = api.deliver("normal.eml", expect=422, changes={"original_sha256": "0" * 64})
    assert refused["error"]["code"] == "original_hash_mismatch"
    assert nothing_accepted(api) and api.count("quarantine") == 1


def test_a_mailbox_of_no_configured_yard_is_refused(api):
    api.deliver("normal.eml", expect=422, mailbox="someone@example.test")
    assert nothing_accepted(api) and api.count("quarantine") == 1


def test_metadata_that_is_not_json_is_refused(api):
    raw = fixture("normal.eml")
    content_type, body = multipart_body({}, raw)
    body = body.replace(b"\r\n\r\n{}\r\n", b"\r\n\r\n{not json\r\n")
    response = api.post_intake(body, content_type)
    assert response.status_code == 422
    assert nothing_accepted(api) and api.count("quarantine") == 1


def test_a_missing_part_is_refused(api):
    content_type, body = multipart_body({"a": 1}, fixture("normal.eml"))
    marker = b"--" + content_type.split("boundary=")[1].encode()
    first_part = body.split(marker)[1]
    response = api.post_intake(marker + first_part + marker + b"--\r\n", content_type)
    assert response.status_code == 422
    assert nothing_accepted(api) and api.count("quarantine") == 1


@pytest.mark.parametrize(
    ("content_type", "status"),
    [("application/json", 415), ("multipart/form-data; boundary=absent", 422)],
)
def test_a_body_that_is_not_usable_multipart_is_refused(api, content_type, status):
    response = api.post_intake(b'{"hello": "synthetic"}', content_type)
    assert response.status_code == status
    assert nothing_accepted(api) and api.count("quarantine") == 1


def test_a_wrong_part_type_is_refused(api):
    raw = fixture("normal.eml")
    event = event_for(raw, "s-1", MAILBOX_A, "2026-11-25T15:00:00Z")
    content_type, body = multipart_body(event, raw)
    body = body.replace(b"Content-Type: message/rfc822", b"Content-Type: text/plain")
    assert api.post_intake(body, content_type).status_code == 415
    assert nothing_accepted(api)


def too_many_parts() -> bytes:
    part = "--b\r\nContent-Type: text/plain\r\n\r\nx\r\n"
    return (
        "From: a@example.test\r\nTo: orders@example-yard.test\r\nSubject: s\r\n"
        "MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=b\r\n\r\n"
        + part * (m.Limits.MIME_PARTS + 1)
        + "--b--\r\n"
    ).encode()


@pytest.mark.parametrize(
    "raw",
    [
        too_many_parts(),
        mail("x\n" * (m.Limits.EMAIL_BODY_LINES + 1)),
        mail("x" * (m.Limits.BODY_CHARS + 1)),
        b"x" * (m.Limits.RAW_EMAIL_BYTES + 1),
    ],
    ids=["mime_parts", "body_lines", "body_chars", "raw_bytes"],
)
def test_over_a_limit_stores_nothing(api, raw):
    refused = api.deliver(raw, expect=413)
    assert refused["error"]["code"] == "payload_too_large"
    assert nothing_accepted(api) and api.count("quarantine") == 0


def test_oversized_metadata_stores_nothing(api):
    changes = {"provider_metadata": {"k": "x" * (m.Limits.JSON_BYTES + 1)}}
    api.deliver("normal.eml", expect=413, changes=changes)
    assert nothing_accepted(api) and api.count("quarantine") == 0


def test_a_parser_crash_is_temporary_and_stores_nothing(tmp_path):
    def crash(raw):
        raise parsing.ParserCrashed(1)

    api = Api(tmp_path, parser=crash)
    refused = api.deliver("normal.eml", expect=503)
    assert refused["error"]["code"] == "temporarily_unavailable"
    assert nothing_accepted(api)


def test_errors_never_repeat_what_was_sent(api):
    marker = "SYNTHETIC-SECRET-MARKER"
    refused = api.deliver(
        mail(marker), expect=422, changes={"channel": marker, marker: marker}
    )
    # The key name is reported as a location; no submitted value is echoed.
    assert all(marker not in d["message"] for d in refused["error"]["details"])
    assert marker not in refused["error"]["message"]


@pytest.mark.parametrize("key", ["external_message_id", "external_event_id"])
def test_an_unencodable_id_is_a_validation_error(api, key):
    refused = api.deliver("normal.eml", expect=422, changes={key: "\ud800"})
    assert refused["error"]["code"] == "validation_failed"
    assert nothing_accepted(api) and api.count("quarantine") == 1


@pytest.mark.parametrize("received", ["0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"])
def test_extreme_receipt_times_do_not_break_any_view(api, received):
    cid = api.deliver("normal.eml", received_at=received)["communication_id"]
    assert api.communication(cid)["record"]["received_at"].startswith(received[:19])
    assert api.draft(cid)["version"] == 1
    assert [i["communication_id"] for i in api.inbox()] == [cid]


# -- processing failures ------------------------------------------------------


class Broken:
    provider, model_version, prompt_version = "synthetic", "broken-1", "none"

    def __init__(self, behaviour):
        self.behaviour = behaviour

    def extract(self, message):
        return self.behaviour(message)


def _raise(error):
    def behaviour(message):
        raise error

    return behaviour


def _with_selection(message):
    proposal = json.loads(RulesExtractor().extract(message))
    proposal["lines"][0]["sku_id"] = "b52cb3a9-82ad-5604-86ec-f1168dcfcd4e"
    return json.dumps(proposal)


@pytest.mark.parametrize(
    ("behaviour", "failure"),
    [
        (_raise(ExtractorTimeout()), "model_timeout"),
        (_raise(ExtractorUnavailable()), "model_unavailable"),
        (_raise(RuntimeError("SYNTHETIC-SECRET-MARKER")), "internal_error"),
        (lambda message: "not json", "model_output_invalid"),
        (lambda message: "{}", "model_output_invalid"),
        (_with_selection, "model_output_invalid"),
    ],
    ids=["timeout", "unavailable", "crash", "not-json", "wrong-shape", "sku-in-output"],
)
def test_processing_failure_keeps_the_item_visible(tmp_path, caplog, behaviour, failure):
    api = Api(tmp_path, extractor=Broken(behaviour))
    cid = api.deliver("normal.eml")["communication_id"]
    detail = api.communication(cid)
    status = detail["status"]
    assert status["processing_state"] == "failed_retryable"
    assert status["failure_code"] == failure
    assert status["employee_message"] == m.FAILURE_MESSAGES[failure]
    assert status["classification"] is None and status["origin_request_id"] is None
    assert api.count("requests") == 0
    assert api.get("downloadOriginal", communication_id=cid).content == fixture("normal.eml")
    assert "processing_failed" in api.item(cid, "needs_review")["attention"]
    assert "SYNTHETIC-SECRET-MARKER" not in caplog.text + json.dumps(detail)
    assert "OSB" not in caplog.text


def test_one_failure_does_not_stop_the_queue(tmp_path):
    def flaky(message):
        if "FAIL" in message.body_text:
            raise ExtractorTimeout()
        return RulesExtractor().extract(message)

    api = Api(tmp_path, extractor=Broken(flaky), auto_process=False)
    bad = api.deliver(mail("FAIL"))["communication_id"]
    good = api.deliver("normal.eml")["communication_id"]
    assert api.processor.process_all() == 2
    assert api.communication(bad)["status"]["processing_state"] == "failed_retryable"
    assert api.communication(good)["status"]["processing_state"] == "completed"


def test_an_invented_value_is_never_accepted(tmp_path):
    """Grounding, not the adapter, decides: 999 appears nowhere in the message."""

    def invent(message):
        proposal = json.loads(RulesExtractor().extract(message))
        proposal["lines"][0]["quantity"]["value"] = "999"
        return json.dumps(proposal)

    api = Api(tmp_path, extractor=Broken(invent))
    cid = api.deliver("normal.eml")["communication_id"]
    quantity = lines_of(api.draft(cid))[0]["quantity"]
    assert quantity["state"] != "extracted" and quantity["value"] is None
    assert "quantity_unresolved" in codes(api.draft(cid)["approval_blockers"])


@pytest.mark.parametrize("enabled", [True, False])
def test_uncertain_mail_follows_the_configured_draft_rule(tmp_path, enabled):
    def uncertain(message):
        proposal = json.loads(RulesExtractor().extract(message))
        proposal["classification"] = "uncertain"
        return json.dumps(proposal)

    api = Api(tmp_path, extractor=Broken(uncertain), draft_for_uncertain=enabled)
    cid = api.deliver("normal.eml")["communication_id"]
    status = api.communication(cid)["status"]
    assert status["classification"] == "uncertain"
    assert (status["origin_request_id"] is not None) is enabled
    if enabled:
        assert "uncertain_classification" in codes(api.draft(cid)["warnings"])
    assert "uncertain_classification" in api.item(cid, "needs_review")["attention"]
