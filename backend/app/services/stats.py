"""Root-level statistics: totals, capacity, extension breakdown, largest files."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.tree import ENTRY_COLUMNS, display_paths
from app.filesystem.usage import disk_usage

from .browse import entry_out
from .roots_service import RootsService


def root_stats(conn: sqlite3.Connection, roots: RootsService, root_id: int, *, top_n: int = 20) -> dict[str, Any]:
    row = roots.get_row(conn, root_id)
    largest = conn.execute(
        f"SELECT {ENTRY_COLUMNS} FROM entries WHERE root_id = ? AND entry_type = 'f' ORDER BY total_size DESC LIMIT ?",
        (root_id, top_n),
    ).fetchall()
    paths = display_paths(conn, {r["parent_id"] for r in largest})
    files = []
    for r in largest:
        item = entry_out(r)
        parent = paths[r["parent_id"]]
        item["dir_path"] = parent
        item["path"] = (parent.rstrip("/") + "/" + r["name"]) if parent != "/" else "/" + r["name"]
        files.append(item)
    stats = json.loads(row["stats_json"]) if row["stats_json"] else {}
    return {
        "root_id": root_id,
        "total_size": row["total_size"] or 0,
        "file_count": row["file_count"] or 0,
        "dir_count": row["dir_count"] or 0,
        "error_count": row["error_count"] or 0,
        "usage": disk_usage(row["path"]),
        "extensions": stats.get("extensions", []),
        "largest_files": files,
    }
