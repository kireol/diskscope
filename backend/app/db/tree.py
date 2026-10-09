"""Tree helpers over the ``entries`` table: lookups, paths and aggregates."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass

from app.filesystem.names import join_name, name_key

ENTRY_COLUMNS = (
    "id, root_id, parent_id, name, name_raw, entry_type, ext, size_bytes, total_size, file_count, "
    "dir_count, error_count, child_count, mtime_ns, inode, device, mode, link_target, error, pending, excluded"
)


def get_entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT {ENTRY_COLUMNS} FROM entries WHERE id = ?", (entry_id,)).fetchone()


def get_root_entry(conn: sqlite3.Connection, root_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT {ENTRY_COLUMNS} FROM entries WHERE root_id = ? AND parent_id IS NULL", (root_id,)).fetchone()


def ancestors(conn: sqlite3.Connection, entry_id: int) -> list[sqlite3.Row]:
    """Rows from the root entry down to ``entry_id`` (inclusive)."""
    rows = conn.execute(
        """
        WITH RECURSIVE chain(id, parent_id, name, name_raw, entry_type, depth) AS (
            SELECT id, parent_id, name, name_raw, entry_type, 0 FROM entries WHERE id = ?
            UNION ALL
            SELECT e.id, e.parent_id, e.name, e.name_raw, e.entry_type, chain.depth + 1
            FROM entries e JOIN chain ON e.id = chain.parent_id
        )
        SELECT id, parent_id, name, name_raw, entry_type FROM chain ORDER BY depth DESC
        """,
        (entry_id,),
    ).fetchall()
    return rows


def fs_parts(chain: list[sqlite3.Row]) -> list[str]:
    """OS path components (below the root) for an :func:`ancestors` chain."""
    return [join_name(r["name"], r["name_raw"]) for r in chain[1:]]


def display_path(chain: list[sqlite3.Row]) -> str:
    return "/" + "/".join(r["name"] for r in chain[1:])


def fs_path(root_path: str, chain: list[sqlite3.Row]) -> str:
    parts = fs_parts(chain)
    return os.path.join(root_path, *parts) if parts else root_path


def display_paths(conn: sqlite3.Connection, parent_ids: set[int]) -> dict[int, str]:
    """Display paths for many directory ids at once (used by search results)."""
    cache: dict[int, str] = {}
    for pid in parent_ids:
        if pid not in cache:
            cache[pid] = display_path(ancestors(conn, pid))
    return cache


def find_child(conn: sqlite3.Connection, parent_id: int, os_name: str) -> sqlite3.Row | None:
    """Find a child by exact on-disk name."""
    from app.filesystem.names import split_name

    display, raw = split_name(os_name)
    key = name_key(display, raw)
    for row in conn.execute(
        f"SELECT {ENTRY_COLUMNS} FROM entries WHERE parent_id = ? AND name = ? COLLATE NOCASE",
        (parent_id, display),
    ):
        if name_key(row["name"], row["name_raw"]) == key:
            return row
    return None


def resolve_display_path(conn: sqlite3.Connection, root_id: int, path: str) -> sqlite3.Row | None:
    """Resolve a display path like ``/Movies/2026`` to an entry (cache only).

    Components ``.`` and ``..`` are rejected rather than interpreted so a
    path can never walk above the root.
    """
    entry = get_root_entry(conn, root_id)
    if entry is None:
        return None
    for part in [p for p in path.split("/") if p]:
        if part in (".", ".."):
            return None
        rows = conn.execute(
            f"SELECT {ENTRY_COLUMNS} FROM entries WHERE parent_id = ? AND name = ?",
            (entry["id"], part),
        ).fetchall()
        if not rows:
            return None
        entry = rows[0]
    return entry


@dataclass
class Totals:
    size: int = 0
    files: int = 0
    dirs: int = 0
    errors: int = 0

    @classmethod
    def of_row(cls, row: sqlite3.Row | None) -> Totals:
        if row is None:
            return cls()
        if row["entry_type"] == "d":
            # A directory contributes itself to its parent's dir count.
            return cls(
                row["total_size"], row["file_count"], row["dir_count"] + 1, row["error_count"] + (1 if row["error"] else 0)
            )
        counted_file = row["entry_type"] in ("f", "o")
        return cls(row["total_size"] if counted_file else 0, 1 if counted_file else 0, 0, 1 if row["error"] else 0)

    def __sub__(self, other: Totals) -> Totals:
        return Totals(self.size - other.size, self.files - other.files, self.dirs - other.dirs, self.errors - other.errors)

    def is_zero(self) -> bool:
        return not (self.size or self.files or self.dirs or self.errors)


def propagate_delta(conn: sqlite3.Connection, dir_id: int, delta: Totals, child_delta: int = 0) -> None:
    """Apply an aggregate change to ``dir_id`` and all of its ancestors.

    ``child_delta`` adjusts the direct child count of ``dir_id`` only.
    Only the ancestor chain is touched; unrelated parts of the tree are not
    recalculated.
    """
    if child_delta:
        conn.execute("UPDATE entries SET child_count = MAX(0, child_count + ?) WHERE id = ?", (child_delta, dir_id))
    if delta.is_zero():
        return
    conn.execute(
        """
        WITH RECURSIVE chain(id) AS (
            SELECT ?
            UNION ALL
            SELECT e.parent_id FROM entries e JOIN chain ON e.id = chain.id WHERE e.parent_id IS NOT NULL
        )
        UPDATE entries SET
            total_size = MAX(0, total_size + ?),
            file_count = MAX(0, file_count + ?),
            dir_count = MAX(0, dir_count + ?),
            error_count = MAX(0, error_count + ?)
        WHERE id IN (SELECT id FROM chain)
        """,
        (dir_id, delta.size, delta.files, delta.dirs, delta.errors),
    )
