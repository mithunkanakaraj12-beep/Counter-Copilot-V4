"""Connections and transactions.

One connection per unit of work. Writers take the write lock when they start
(``BEGIN IMMEDIATE``), so a check and the write that depends on it cannot interleave
with another writer.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core import synthetic
from app.core.contract import models as m

SCHEMA = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, path: Path, busy_timeout_seconds: float = 5.0):
        self.path = Path(path)
        self.busy_timeout = busy_timeout_seconds

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self.busy_timeout, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _transaction(self, begin: str) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute(begin)
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    def write(self):
        return self._transaction("BEGIN IMMEDIATE")

    def read(self):
        """A consistent snapshot for one response."""
        return self._transaction("BEGIN")

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self.connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(SCHEMA.read_text(encoding="utf-8"))
        finally:
            connection.close()

    def seed_synthetic_catalog(self, yards: list[dict] | None = None) -> None:
        """Loads yards, mailboxes and SKUs that are not there yet. It overwrites nothing."""
        with self.write() as db:
            for yard in synthetic.yards() if yards is None else yards:
                db.execute(
                    "INSERT OR IGNORE INTO yards VALUES (?, ?, ?, ?)",
                    (yard["yard_id"], yard["name"], yard["timezone"], yard["catalog_version"]),
                )
                for address in yard["mailboxes"]:
                    db.execute(
                        "INSERT OR IGNORE INTO yard_mailboxes VALUES (?, ?)",
                        (yard["yard_id"], address.casefold()),
                    )
                for item in yard["skus"]:
                    sku = m.SkuSnapshot.model_validate_json(json.dumps(item))
                    db.execute(
                        "INSERT OR IGNORE INTO skus VALUES (?, ?, ?, ?)",
                        (yard["yard_id"], str(sku.sku_id), sku.code, sku.model_dump_json()),
                    )
