"""Directory browsing from the cache with keyset (cursor) pagination.

A page is fetched with ``WHERE parent_id = ? AND (sort columns) > cursor``
rather than OFFSET, so page N of a directory with hundreds of thousands of
children costs the same as page 1. Every sort ends with ``id`` as a unique
tie-breaker, which makes cursors exact.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from app.db.tree import ENTRY_COLUMNS, ancestors, display_path, fs_path, get_entry, get_root_entry

from .errors import Invalid, NotFound

SortKey = Literal["name", "size", "files", "items", "mtime", "type"]
SORT_KEYS: tuple[str, ...] = ("name", "size", "files", "items", "mtime", "type")

# Sort key -> list of (SQL expression, row column).
_SORTS: dict[str, list[tuple[str, str]]] = {
    "name": [("name COLLATE NOCASE", "name")],
    "size": [("total_size", "total_size")],
    "files": [("file_count", "file_count")],
    "items": [("child_count", "child_count")],
    "mtime": [("mtime_ns", "mtime_ns")],
    "type": [("entry_type", "entry_type"), ("ext", "ext"), ("name COLLATE NOCASE", "name")],
}


def entry_out(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "name": row["name"],
        "type": {"f": "file", "d": "dir", "l": "link", "o": "other"}[row["entry_type"]],
        "ext": row["ext"],
        "size": row["size_bytes"],
        "total_size": row["total_size"],
        "file_count": row["file_count"],
        "dir_count": row["dir_count"],
        "child_count": row["child_count"],
        "error_count": row["error_count"],
        "mtime": row["mtime_ns"] // 1_000_000 if row["mtime_ns"] else None,
        "link_target": row["link_target"],
        "error": row["error"],
        "pending": bool(row["pending"]),
        "raw_name": row["name_raw"] is not None,
        "excluded": bool(row["excluded"]),
    }


def _add_linked_roots(conn: sqlite3.Connection, root_id: int, parent_chain: list[sqlite3.Row],
                      items: list[tuple[sqlite3.Row, dict[str, Any]]]) -> None:  # fmt: skip
    """Point excluded placeholders at the enabled root that indexes that path, if any.

    Matches a root at the excluded path itself or nested below it (the
    closest one wins), e.g. an excluded ``/mnt`` links to a root at
    ``/mnt/storage``.
    """
    excluded = [(row, out) for row, out in items if row["excluded"]]
    if not excluded:
        return
    roots = conn.execute("SELECT id, name, path FROM roots WHERE enabled = 1").fetchall()
    own = next((r for r in roots if r["id"] == root_id), None)
    if own is None:
        return
    for row, out in excluded:
        path = fs_path(own["path"], [*parent_chain, row])
        prefix = path.rstrip(os.sep) + os.sep
        matches = [r for r in roots if r["id"] != root_id and (r["path"] == path or r["path"].startswith(prefix))]
        if matches:
            best = min(matches, key=lambda r: len(r["path"]))
            out["linked_root"] = {"id": best["id"], "name": best["name"]}


@dataclass
class _Order:
    cols: list[tuple[str, str]]
    desc: bool

    def order_by(self, reverse: bool = False) -> str:
        direction = "DESC" if self.desc != reverse else "ASC"
        return ", ".join(f"{expr} {direction}" for expr, _ in self.cols) + f", id {direction}"

    def after(self, values: list[Any], *, reverse: bool = False, inclusive: bool = False) -> tuple[str, list[Any]]:
        """SQL predicate selecting rows strictly after (or before) ``values``."""
        exprs = [expr for expr, _ in self.cols] + ["id"]
        op = "<" if self.desc != reverse else ">"
        clauses, params = [], []
        for i, expr in enumerate(exprs):
            parts = [f"{exprs[j]} = ?" for j in range(i)]
            last_op = op + ("=" if inclusive and i == len(exprs) - 1 else "")
            parts.append(f"{expr} {last_op} ?")
            clauses.append("(" + " AND ".join(parts) + ")")
            params.extend(values[: i + 1])
        return "(" + " OR ".join(clauses) + ")", params


def _order(sort: str, order: str, dirs_first: bool) -> _Order:
    if sort not in _SORTS:
        raise Invalid(f"Unknown sort '{sort}'")
    cols = list(_SORTS[sort])
    desc = order == "desc"
    if dirs_first:
        # Directories first regardless of direction: flip the flag with the direction.
        cols.insert(0, ("(entry_type <> 'd')" if not desc else "(entry_type = 'd')", "_not_dir" if not desc else "_is_dir"))
    return _Order(cols, desc)


def _encode_cursor(values: list[Any], key: str) -> str:
    raw = json.dumps([key, values], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str, key: str, n: int) -> list[Any]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        ckey, values = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise Invalid("Invalid cursor") from exc
    if ckey != key or not isinstance(values, list) or len(values) != n:
        raise Invalid("Cursor does not match the current sort")
    for v in values:
        if not isinstance(v, (int, str)) or isinstance(v, bool):
            raise Invalid("Invalid cursor")
    return values


def _row_values(order: _Order, row: sqlite3.Row) -> list[Any]:
    out = []
    for _, col in order.cols:
        if col == "_not_dir":
            out.append(int(row["entry_type"] != "d"))
        elif col == "_is_dir":
            out.append(int(row["entry_type"] == "d"))
        else:
            out.append(row[col])
    out.append(row["id"])
    return out


def target_dir(conn: sqlite3.Connection, root_id: int, *, entry_id: int | None = None, path: str | None = None) -> int | None:
    """Id of the directory a browse request would show, or None if it does not resolve."""
    from app.db.tree import resolve_display_path

    if entry_id is not None:
        row = get_entry(conn, entry_id)
    elif path:
        row = resolve_display_path(conn, root_id, path)
    else:
        row = get_root_entry(conn, root_id)
    if row is None or row["root_id"] != root_id or row["entry_type"] != "d":
        return None
    return int(row["id"])


def browse(
    conn: sqlite3.Connection,
    root_id: int,
    *,
    entry_id: int | None = None,
    path: str | None = None,
    sort: str = "size",
    order: str = "desc",
    dirs_first: bool = False,
    limit: int = 250,
    cursor: str | None = None,
    direction: str = "next",
    focus: int | None = None,
    only_dirs: bool = False,
) -> dict[str, Any]:
    from app.db.tree import resolve_display_path

    if entry_id is not None:
        directory = get_entry(conn, entry_id)
        if directory is None or directory["root_id"] != root_id:
            raise NotFound("Directory not found in cache (it may have been removed by a rescan)")
    elif path:
        directory = resolve_display_path(conn, root_id, path)
        if directory is None:
            raise NotFound("Path not found in cache")
    else:
        directory = get_root_entry(conn, root_id)
        if directory is None:
            return {"dir": None, "path": "/", "breadcrumbs": [], "items": [], "total": 0,
                    "next_cursor": None, "prev_cursor": None, "start_index": 0}  # fmt: skip
    if directory["entry_type"] != "d":
        raise Invalid("Not a directory")

    ordering = _order(sort, order, dirs_first)
    key = f"{sort}:{order}:{int(dirs_first)}"
    ncols = len(ordering.cols) + 1
    base_where = "parent_id = ?" + (" AND entry_type = 'd'" if only_dirs else "")
    base_params: list[Any] = [directory["id"]]

    def fetch(extra: str, params: list[Any], reverse: bool, n: int) -> list[sqlite3.Row]:
        sql = f"SELECT {ENTRY_COLUMNS} FROM entries WHERE {base_where}{extra} ORDER BY {ordering.order_by(reverse)} LIMIT ?"
        rows = conn.execute(sql, (*base_params, *params, n)).fetchall()
        return rows[::-1] if reverse else rows

    if focus is not None:
        focus_row = get_entry(conn, focus)
        if focus_row is None or focus_row["parent_id"] != directory["id"]:
            focus = None
        else:
            fvals = _row_values(ordering, focus_row)
            pred, p = ordering.after(fvals, reverse=True)
            before = fetch(" AND " + pred, p, True, limit // 2)
            pred, p = ordering.after(fvals, inclusive=True)
            rows = before + fetch(" AND " + pred, p, False, limit - len(before))
    if focus is None:
        if cursor:
            values = _decode_cursor(cursor, key, ncols)
            reverse = direction == "prev"
            pred, p = ordering.after(values, reverse=reverse)
            rows = fetch(" AND " + pred, p, reverse, limit)
        else:
            rows = fetch("", [], False, limit)

    total = conn.execute(f"SELECT count(*) FROM entries WHERE {base_where}", base_params).fetchone()[0]
    start_index = 0
    next_cursor = prev_cursor = None
    if rows:
        first_vals = _row_values(ordering, rows[0])
        last_vals = _row_values(ordering, rows[-1])
        pred, p = ordering.after(first_vals, reverse=True)
        start_index = conn.execute(f"SELECT count(*) FROM entries WHERE {base_where} AND {pred}", (*base_params, *p)).fetchone()[
            0
        ]
        if start_index > 0:
            prev_cursor = _encode_cursor(first_vals, key)
        if start_index + len(rows) < total:
            next_cursor = _encode_cursor(last_vals, key)

    chain = ancestors(conn, directory["id"])
    items = [(r, entry_out(r)) for r in rows]
    _add_linked_roots(conn, root_id, chain, items)
    return {
        "dir": entry_out(directory),
        "path": display_path(chain),
        "breadcrumbs": [{"id": r["id"], "name": r["name"]} for r in chain],
        "items": [out for _, out in items],
        "total": total,
        "start_index": start_index,
        "next_cursor": next_cursor,
        "prev_cursor": prev_cursor,
    }


def entry_details(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = get_entry(conn, entry_id)
    if row is None:
        raise NotFound("Entry not found")
    chain = ancestors(conn, entry_id)
    out = entry_out(row)
    out["root_id"] = row["root_id"]
    out["path"] = display_path(chain)
    out["breadcrumbs"] = [{"id": r["id"], "name": r["name"]} for r in chain]
    out["mode"] = row["mode"]
    out["inode"] = row["inode"]
    _add_linked_roots(conn, row["root_id"], chain[:-1], [(row, out)])
    return out


def list_errors(conn: sqlite3.Connection, root_id: int, limit: int = 200, offset: int = 0) -> dict[str, Any]:
    rows = conn.execute(
        f"SELECT {ENTRY_COLUMNS} FROM entries WHERE root_id = ? AND error IS NOT NULL ORDER BY id LIMIT ? OFFSET ?",
        (root_id, limit, offset),
    ).fetchall()
    total = conn.execute("SELECT count(*) FROM entries WHERE root_id = ? AND error IS NOT NULL", (root_id,)).fetchone()[0]
    items = []
    for r in rows:
        item = entry_out(r)
        item["path"] = display_path(ancestors(conn, r["id"]))
        items.append(item)
    return {"items": items, "total": total}
