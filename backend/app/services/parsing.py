"""Runs the contract parser, in a process that can be stopped (contract section 2).

``derive_email`` checks its 30-second limit only between steps, so the service runs it in a
child process and kills it when the limit passes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.core.contract import email_derivation
from app.core.contract import models as m

BACKEND_DIR = Path(__file__).resolve().parents[2]
WORKER = "app.services.parse_worker"
STARTUP_ALLOWANCE_SECONDS = 5

LimitExceeded = email_derivation.LimitExceeded


def parse_inline(raw: bytes) -> m.ParsedContent:
    return email_derivation.derive_email(raw)


def parse_isolated(
    raw: bytes,
    timeout: float = m.Limits.PARSE_SECONDS + STARTUP_ALLOWANCE_SECONDS,
    command: tuple[str, ...] = (sys.executable, "-m", WORKER),
) -> m.ParsedContent:
    """Raises LimitExceeded on any approved limit, including time.

    Raises ParserCrashed if the child dies: the caller must not treat that as success."""
    try:
        done = subprocess.run(
            command, input=raw, capture_output=True, timeout=timeout, cwd=BACKEND_DIR
        )
    except subprocess.TimeoutExpired as error:
        raise LimitExceeded("parse_seconds") from error
    if done.returncode != 0:
        raise ParserCrashed(done.returncode)
    result = json.loads(done.stdout)
    if "limit" in result:
        raise LimitExceeded(result["limit"])
    return m.ParsedContent.model_validate_json(json.dumps(result["parsed"]))


class ParserCrashed(Exception):
    """The parser process failed for a reason unrelated to the message's readability."""
