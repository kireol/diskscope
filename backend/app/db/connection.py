"""SQLite connection management.

DiskScope uses the standard-library ``sqlite3`` driver directly: the data
model is a single large tree table where hand-written SQL (keyset
pagination, recursive CTEs, FTS5) matters more than ORM convenience.

Connections run in autocommit mode (``isolation_level=None``); writers use
explicit ``BEGIN IMMEDIATE`` transactions via :func:`transaction`.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

BUSY_TIMEOUT_MS = 30_000


def _configure(conn: sqlite3.Connection, *, cache_kib: int) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL lets API readers proceed while the scanner writes. NORMAL is
    # durable against application crashes in WAL mode; the last commits may
    # be lost only on OS crash/power loss, which is acceptable for a cache.
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute(f"PRAGMA cache_size = -{cache_kib}")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)

    def connect(self, *, cache_kib: int = 16_384) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False)
        _configure(conn, cache_kib=cache_kib)
        return conn

    def init(self) -> None:
        """Create the database file, enable WAL and apply migrations."""
        from .migrations import migrate

        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            migrate(conn)
        finally:
            conn.close()

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def now() -> float:
    return time.time()
