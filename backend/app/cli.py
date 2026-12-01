"""Development commands. Run from the ``backend`` directory:

    python -m app.cli serve
    python -m app.cli send ../tests/fixtures/emails/normal.eml --message-id demo-1
    python -m app.cli process
    python -m app.cli demo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from app.core import config
from app.core.contract import models as m


def multipart_body(metadata: dict, raw: bytes) -> tuple[str, bytes]:
    boundary = uuid.uuid4().hex
    pieces = []
    for name, kind, data in (
        ("metadata", "application/json", json.dumps(metadata).encode("utf-8")),
        ("original", "message/rfc822", raw),
    ):
        pieces.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; filename="{name}"\r\n'
                f"Content-Type: {kind}\r\n\r\n"
            ).encode("ascii")
            + data
            + b"\r\n"
        )
    pieces.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(pieces)


def event_for(
    raw: bytes, message_id: str, mailbox: str, received_at: str, thread_id: str | None = None
) -> dict:
    """Synthetic transport facts. ``message_id`` stands for the mail source's stable ID."""
    return {
        "schema_version": m.SCHEMA_VERSION,
        "channel": "email",
        "external_message_id": message_id,
        "external_event_id": f"synthetic-event-{uuid.uuid4()}",
        "provider_thread_id": thread_id,
        "received_at": received_at,
        "envelope_recipients": [mailbox],
        "provider_metadata": {"source": "synthetic"},
        "original_sha256": hashlib.sha256(raw).hexdigest(),
    }


def http(url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback only
    try:
        with opener.open(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def serve(args) -> None:
    import uvicorn

    from app.api.app import create_app

    if args.host not in config.LOOPBACK_HOSTS:
        sys.exit("The development server binds to a loopback address only.")
    settings = config.development_settings()
    app = create_app(settings)
    print(
        "SYNTHETIC DEVELOPMENT ONLY. Stub credentials (not production authentication):\n"
        f"  adapter:  Authorization: Bearer {settings.adapters[0].token}\n"
        f"  employee: Cookie: cc_session={settings.employees[0].token}\n"
        f"  yard_id:  {settings.adapters[0].yard_id}\n"
        f"  database: {settings.database_path}",
        file=sys.stderr,
    )
    # Access logs would record query strings, which can contain sender search text.
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


def send(args) -> None:
    token = os.environ.get("CC_DEV_ADAPTER_TOKEN")
    if not token:
        sys.exit("Set CC_DEV_ADAPTER_TOKEN to the token the server printed.")
    raw = Path(args.file).read_bytes()
    event = event_for(
        raw,
        args.message_id or f"synthetic-{hashlib.sha256(raw).hexdigest()[:24]}",
        args.mailbox,
        args.received_at or _now(),
        args.thread_id,
    )
    content_type, body = multipart_body(event, raw)
    status, answer = http(
        f"{args.url}/api/v1/inbound/events",
        {"Authorization": f"Bearer {token}", "Content-Type": content_type},
        body,
    )
    print(status, answer.decode("utf-8"))


def _now() -> str:
    from app.core import clock

    return clock.text(clock.now())


def process(args) -> None:
    from app.db.database import Database
    from app.extraction.rules import RulesExtractor
    from app.services.processing import Processor

    settings = config.development_settings()
    database = Database(settings.database_path)
    database.initialize()
    database.seed_synthetic_catalog()
    processor = Processor(database, RulesExtractor(), settings.draft_for_uncertain)
    print(f"processed {processor.process_all()}")


def demo(args) -> None:
    from app import demo as workflow

    workflow.run()


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("serve", help="run the development API on a loopback address")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8000)
    run.set_defaults(handler=serve)

    post = commands.add_parser("send", help="post a synthetic .eml file to the running API")
    post.add_argument("file")
    post.add_argument("--url", default="http://127.0.0.1:8000")
    post.add_argument("--message-id", help="stable synthetic source ID; default: file digest")
    post.add_argument("--thread-id")
    post.add_argument("--received-at")
    post.add_argument("--mailbox", default="orders@example-yard.test")
    post.set_defaults(handler=send)

    work = commands.add_parser("process", help="process every queued message")
    work.set_defaults(handler=process)

    show = commands.add_parser("demo", help="run the synthetic workflow over real HTTP")
    show.set_defaults(handler=demo)

    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
