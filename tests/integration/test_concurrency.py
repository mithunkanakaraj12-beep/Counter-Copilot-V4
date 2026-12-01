"""Simultaneous deliveries and workers, called on the services directly with real threads."""

import json
from concurrent.futures import ThreadPoolExecutor

from app.cli import event_for
from app.core import errors
from tests.support import MAILBOX_A, RECEIVED, Api, fixture, mail

WORKERS = 8


def together(function, arguments) -> list:
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(function, arguments))


def ingest(api, raw: bytes, message_id: str):
    event = event_for(raw, message_id, MAILBOX_A, RECEIVED)
    try:
        return api.app.state.intake.ingest(
            api.settings.adapters[0], json.dumps(event).encode(), raw
        ).status
    except errors.ApiError as error:
        return error.status


def test_simultaneous_identical_deliveries_create_one_record(tmp_path):
    api = Api(tmp_path, auto_process=False)
    raw = fixture("normal.eml")
    results = together(lambda _: ingest(api, raw, "source-1"), range(24))
    assert sorted(results) == [200] * 23 + [202]
    assert api.count("communications") == api.count("originals") == 1
    assert api.count("processing_jobs") == 1


def test_simultaneous_different_content_under_one_id_keeps_one_and_holds_the_rest(tmp_path):
    api = Api(tmp_path, auto_process=False)
    versions = [mail(f"Need {n} sheets 7/16 OSB.") for n in range(1, 13)]
    results = together(lambda raw: ingest(api, raw, "source-1"), versions)
    assert sorted(results) == [202] + [409] * 11
    assert api.count("communications") == 1
    assert api.count("quarantine") == 11
    held = {row["content"] for row in api.rows("SELECT content FROM quarantine")}
    (kept,) = [row["content"] for row in api.rows("SELECT content FROM originals")]
    assert held | {kept} == set(versions)


def test_simultaneous_workers_process_each_job_once(tmp_path):
    api = Api(tmp_path, auto_process=False)
    for n in range(1, 17):
        assert ingest(api, mail(f"Need {n} sheets 7/16 OSB."), f"source-{n}") == 202
    handled = together(lambda _: api.processor.process_all(), range(WORKERS))
    assert sum(handled) == 16
    assert api.count("requests") == api.count("extraction_runs") == 16
    assert {r["attempt_count"] for r in api.rows("SELECT * FROM communication_status")} == {1}
