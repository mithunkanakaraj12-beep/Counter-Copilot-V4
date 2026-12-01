"""Child process: raw email on stdin, parsed content or the exceeded limit on stdout."""

from __future__ import annotations

import json
import sys

from app.core.contract import email_derivation


def main() -> None:
    try:
        parsed = email_derivation.derive_email(sys.stdin.buffer.read())
        result = {"parsed": parsed.model_dump(mode="json")}
    except email_derivation.LimitExceeded as error:
        result = {"limit": error.limit}
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))


if __name__ == "__main__":
    main()
