"""The synthetic workflow over real HTTP, with a throwaway database.

    cd backend && python -m app.cli demo
"""

from __future__ import annotations

import json
import secrets
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from app import cli
from app.api.app import create_app
from app.core import config
from app.core.contract import REPOSITORY

FIXTURES = REPOSITORY / "tests" / "fixtures" / "emails"

# (label, fixture, synthetic source message ID, received_at)
DELIVERIES = (
    ("new request", "normal.eml", "demo-1", "2026-11-25T15:00:00Z"),
    ("identical redelivery", "normal.eml", "demo-1", "2026-11-25T15:00:00Z"),
    ("conflicting redelivery", "conflict-redelivery.eml", "demo-1", "2026-11-25T15:05:00Z"),
    ("linked reply", "follow-up-reply.eml", "demo-2", "2026-11-25T15:10:00Z"),
    ("correction", "correction.eml", "demo-3", "2026-11-25T15:20:00Z"),
    ("missing unit", "missing-units.eml", "demo-4", "2026-11-25T15:30:00Z"),
    ("unmatched items", "unmatched.eml", "demo-5", "2026-11-25T15:40:00Z"),
    ("non-request", "non-request.eml", "demo-6", "2026-11-25T15:50:00Z"),
    ("unreadable mail", "malformed.eml", "demo-7", "2026-11-25T16:00:00Z"),
)


def _value(field: dict) -> str:
    value = field["value"]
    if isinstance(value, dict):
        value = value["text"]
    if field["state"] == "ambiguous":
        readings = [c["text"] if isinstance(c, dict) else c for c in field["candidates"]]
        return f"AMBIGUOUS({field['ambiguity_reason']}{', ' + str(readings) if readings else ''})"
    return "MISSING" if field["state"] == "missing" else str(value)


def run() -> None:
    environ = {
        "CC_DEV_ADAPTER_TOKEN": secrets.token_urlsafe(24),
        "CC_DEV_EMPLOYEE_TOKEN": secrets.token_urlsafe(24),
    }
    with tempfile.TemporaryDirectory() as directory:
        environ["CC_SQLITE_PATH"] = str(Path(directory) / "demo.sqlite3")
        settings = config.development_settings(environ)
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(settings), host="127.0.0.1", port=0,
                log_level="warning", access_log=False,
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            if not thread.is_alive():
                raise SystemExit("the demo server did not start")
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            _workflow(f"http://127.0.0.1:{port}", settings)
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def _workflow(base: str, settings) -> None:
    adapter = {"Authorization": f"Bearer {settings.adapters[0].token}"}
    employee = {"Cookie": f"cc_session={settings.employees[0].token}"}
    yard = f"{base}/api/v1/yards/{settings.adapters[0].yard_id}"

    def get(url: str) -> dict:
        status, body = cli.http(url, employee)
        if status != 200:
            raise SystemExit(f"{status} {body.decode()}")
        return json.loads(body)

    def drain() -> None:
        deadline = time.monotonic() + 30
        while get(f"{yard}/inbox/counts")["processing"]:
            if time.monotonic() > deadline:
                raise SystemExit("processing did not finish")
            time.sleep(0.1)

    print("== Intake (synthetic mail) ==")
    originals = {}
    for label, name, message_id, received in DELIVERIES:
        raw = (FIXTURES / name).read_bytes()
        event = cli.event_for(raw, message_id, "orders@example-yard.test", received)
        content_type, body = cli.multipart_body(event, raw)
        status, answer = cli.http(
            f"{base}/api/v1/inbound/events", {**adapter, "Content-Type": content_type}, body
        )
        data = json.loads(answer)
        outcome = (
            data["error"]["code"]
            if "error" in data
            else f"duplicate={data['duplicate']} state={data['processing_state']}"
        )
        print(f"  {status} {label:24} {outcome}")
        if status == 202:
            originals[data["communication_id"]] = raw
        drain()

    print("\n== Inbox (needs_review) ==")
    items = get(f"{yard}/inbox?limit=100")["items"]
    for item in reversed(items):
        request = item["request"]
        print(
            f"  {item['subject']!r:32} {item['processing_state']:16} "
            f"{item['classification'] or '-':17} "
            f"draft={'yes' if request else 'no ':3} attention={item['attention']}"
        )

    print("\n== Review drafts ==")
    for item in reversed(items):
        if not item["request"]:
            continue
        detail = get(f"{yard}/requests/{item['request']['request_id']}")
        print(f"\n  {item['subject']!r}  v{detail['version']} {detail['review_state']}")
        for line in detail["content"]["lines"]:
            print(f"    line {line['position']}: \"{line['raw_wording']}\"")
            print(
                "      qty={} unit={} dimensions={} product={}".format(
                    _value(line["quantity"]), _value(line["unit"]),
                    _value(line["dimensions"]), _value(line["product"]),
                )
            )
            match = line["match"]
            shown = ", ".join(
                c["sku"]["code"]
                + "["
                + ",".join(f"{e['attribute']}:{e['outcome']}" for e in c["attribute_evidence"])
                + f",unit:{c['unit_check']['status']}]"
                for c in match["candidates"]
            )
            print(f"      catalog: {match['status']} {shown}  selected={match['selection']}")
        print(f"    warnings: {[w['code'] for w in detail['warnings']]}")
        print(f"    blockers: {[b['code'] for b in detail['approval_blockers']]}")
        for entry in detail["related_messages"]:
            print(
                f"    linked: {entry['relation']} {entry['subject']!r} "
                f"has_conflicting_redelivery={entry['has_conflicting_redelivery']}"
            )

    print("\n== Preserved originals ==")
    same = sum(
        cli.http(f"{yard}/communications/{cid}/original", employee)[1] == raw
        for cid, raw in originals.items()
    )
    print(f"  {same} of {len(originals)} downloads are byte-identical to what was sent")
    print(f"\n== Counts ==\n  {get(f'{yard}/inbox/counts')}")
