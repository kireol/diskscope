from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.db.connection import Database
from app.db.tree import ancestors, display_path

KB = 1024
MB = 1024 * KB
GB = 1024 * MB


def make_file(path: Path, size: int = 0) -> Path:
    """Create a (sparse) file of an exact apparent size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)
    return path


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "data" / "test.db")
    database.init()
    return database


@pytest.fixture
def conn(db: Database) -> Iterator[sqlite3.Connection]:
    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def fsroot(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    return root


def add_root(db: Database, path: Path | str, name: str = "Test", allow_writes: bool = True) -> int:
    with db.session() as c:
        now = time.time()
        cur = c.execute(
            "INSERT INTO roots (name, path, enabled, allow_writes, created_at, updated_at) VALUES (?, ?, 1, ?, ?, ?)",
            (name, str(path), 1 if allow_writes else 0, now, now),
        )
        return int(cur.lastrowid or 0)


def rows_by_path(db: Database, root_id: int) -> dict[str, sqlite3.Row]:
    with db.session() as c:
        out = {}
        for row in c.execute("SELECT * FROM entries WHERE root_id = ?", (root_id,)):
            out[display_path(ancestors(c, row["id"]))] = row
        return out


def is_root_user() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0
