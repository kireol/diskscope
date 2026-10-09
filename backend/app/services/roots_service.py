"""Filesystem root configuration."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from dataclasses import dataclass

from app.config import Config
from app.db.connection import Database, transaction

from .errors import Conflict, Invalid, NotFound

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Root:
    id: int
    name: str
    path: str
    enabled: bool
    allow_writes: bool

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Root:
        return cls(row["id"], row["name"], row["path"], bool(row["enabled"]), bool(row["allow_writes"]))


def _within(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip(os.sep) + os.sep)


class RootsService:
    def __init__(self, db: Database, config: Config):
        self.db = db
        self.config = config

    # ---------------------------------------------------------------- queries

    def list_rows(self, conn: sqlite3.Connection) -> list[sqlite3.Row]:
        return conn.execute(
            """
            SELECT r.*, e.id AS top_id, e.total_size, e.file_count, e.dir_count, e.error_count, e.pending
            FROM roots r LEFT JOIN entries e ON e.root_id = r.id AND e.parent_id IS NULL
            ORDER BY r.sort_order, r.id
            """
        ).fetchall()

    def get_row(self, conn: sqlite3.Connection, root_id: int) -> sqlite3.Row:
        row = conn.execute(
            """
            SELECT r.*, e.id AS top_id, e.total_size, e.file_count, e.dir_count, e.error_count, e.pending
            FROM roots r LEFT JOIN entries e ON e.root_id = r.id AND e.parent_id IS NULL
            WHERE r.id = ?
            """,
            (root_id,),
        ).fetchone()
        if row is None:
            raise NotFound("Root not found")
        return row

    def get(self, conn: sqlite3.Connection, root_id: int) -> Root:
        return Root.from_row(self.get_row(conn, root_id))

    # ------------------------------------------------------------- validation

    def validate_path(self, path: str, *, allow_writes: bool) -> str:
        if not path or not os.path.isabs(path):
            raise Invalid("Root path must be an absolute path visible to the DiskScope process")
        if "\x00" in path:
            raise Invalid("Invalid path")
        real = os.path.realpath(os.path.normpath(path))
        if not os.path.isdir(real):
            raise Invalid(f"Path does not exist or is not a directory: {path}")
        prefixes = self.config.allowed_root_prefixes
        if prefixes and not any(_within(real, os.path.realpath(p)) for p in prefixes):
            raise Invalid("Path is outside the allowed root prefixes (DISKSCOPE_ALLOWED_ROOT_PREFIXES)")
        data_dir = os.path.realpath(self.config.data_dir)
        if allow_writes and _within(data_dir, real):
            raise Invalid("A writable root must not contain DiskScope's data directory")
        return real

    # --------------------------------------------------------------- mutation

    def create(self, name: str, path: str, *, enabled: bool = True, allow_writes: bool = False) -> int:
        name = name.strip()
        if not name or len(name) > 100:
            raise Invalid("Root name must be 1-100 characters")
        real = self.validate_path(path, allow_writes=allow_writes)
        now = time.time()
        with self.db.session() as conn, transaction(conn):
            if conn.execute("SELECT 1 FROM roots WHERE path = ?", (real,)).fetchone():
                raise Conflict("A root with this path already exists")
            order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM roots").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO roots (name, path, enabled, allow_writes, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, real, int(enabled), int(allow_writes), order, now, now),
            )
            root_id = int(cur.lastrowid or 0)
        log.info("root created", extra={"root_id": root_id, "root_name": name, "path": real, "allow_writes": allow_writes})
        return root_id

    def update(
        self,
        root_id: int,
        *,
        name: str | None = None,
        path: str | None = None,
        enabled: bool | None = None,
        allow_writes: bool | None = None,
    ) -> bool:
        """Update a root. Returns True when the path changed (cache cleared)."""
        with self.db.session() as conn:
            current = self.get(conn, root_id)
        fields: dict[str, object] = {}
        if name is not None:
            name = name.strip()
            if not name or len(name) > 100:
                raise Invalid("Root name must be 1-100 characters")
            fields["name"] = name
        writes = current.allow_writes if allow_writes is None else allow_writes
        new_path = None
        if path is not None:
            new_path = self.validate_path(path, allow_writes=writes)
            if new_path != current.path:
                fields["path"] = new_path
        elif allow_writes:
            self.validate_path(current.path, allow_writes=True)
        if enabled is not None:
            fields["enabled"] = int(enabled)
        if allow_writes is not None:
            fields["allow_writes"] = int(allow_writes)
        if not fields:
            return False
        path_changed = "path" in fields
        fields["updated_at"] = time.time()
        with self.db.session() as conn, transaction(conn):
            if path_changed:
                if conn.execute("SELECT 1 FROM roots WHERE path = ? AND id <> ?", (new_path, root_id)).fetchone():
                    raise Conflict("A root with this path already exists")
                conn.execute("DELETE FROM entries WHERE root_id = ?", (root_id,))
                fields.update(scan_status="never", scan_error=None, last_scan_completed=None, stats_json=None)
            cols = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE roots SET {cols} WHERE id = ?", (*fields.values(), root_id))
        log.info("root updated", extra={"root_id": root_id, "fields": sorted(fields)})
        return path_changed

    def delete(self, root_id: int) -> None:
        with self.db.session() as conn:
            self.get(conn, root_id)
            # Delete the cached tree in chunks so a huge root does not hold the
            # write lock for a long time.
            while True:
                with transaction(conn):
                    cur = conn.execute(
                        "DELETE FROM entries WHERE id IN (SELECT id FROM entries WHERE root_id = ? ORDER BY id DESC LIMIT 20000)",
                        (root_id,),
                    )
                if cur.rowcount <= 0:
                    break
            with transaction(conn):
                conn.execute("DELETE FROM roots WHERE id = ?", (root_id,))
        log.info("root deleted", extra={"root_id": root_id})

    # -------------------------------------------------------------- bootstrap

    def bootstrap(self) -> None:
        """Seed roots on first start from DISKSCOPE_ROOTS or DISKSCOPE_ROOTS_DIR."""
        with self.db.session() as conn:
            if conn.execute("SELECT 1 FROM roots LIMIT 1").fetchone():
                return
        candidates: list[tuple[str, str, bool]] = []
        if self.config.roots_spec:
            # "Name=/path[:rw];Other=/path2"
            for part in self.config.roots_spec.split(";"):
                part = part.strip()
                if not part:
                    continue
                name, sep, path = part.partition("=")
                if not sep:
                    name, path = os.path.basename(part.rstrip("/")) or part, part
                path = path.strip()
                writes = path.endswith(":rw")
                if writes or path.endswith(":ro"):
                    path = path[:-3]
                candidates.append((name.strip(), path, writes))
        elif self.config.roots_dir and os.path.isdir(self.config.roots_dir):
            for entry in sorted(os.scandir(self.config.roots_dir), key=lambda e: e.name):
                if entry.is_dir(follow_symlinks=True):
                    candidates.append((entry.name.replace("_", " ").replace("-", " ").title(), entry.path, False))
        for name, path, writes in candidates:
            try:
                self.create(name, path, allow_writes=writes)
            except (Invalid, Conflict) as exc:
                log.warning("skipping configured root", extra={"root_name": name, "path": path, "error": exc.message})
