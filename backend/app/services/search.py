"""Name search over the cache.

Query syntax (all parts optional, combined with AND):

``movie``           name contains "movie" (several words: all must match)
``"two words"``     name contains the exact phrase
``*.mkv``           extension is mkv (several ``*.ext`` terms: any of them)
``ext:mkv,iso``     same as ``*.mkv *.iso``
``movie*2026``      glob pattern on the full name (``*``, ``?``, ``[abc]``)
``>10GB``           size greater than (also ``>=``, ``<``, ``<=``, ``=``;
                    units B, K/KB/KiB, M, G, T - all binary, 1K = 1024)
``type:file``       file | dir | link | other

Case-insensitive by default. Substring terms of three or more characters
use the FTS5 trigram index; shorter ones and globs fall back to scanning.
Sizes of directories are their recursive totals.
"""

from __future__ import annotations

import re
import shlex
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

from app.db.tree import ENTRY_COLUMNS, display_paths

from .browse import entry_out
from .errors import Invalid

MAX_RESULTS = 1000
COUNT_CAP = 10_000
TIME_LIMIT_SECONDS = 10.0

_SIZE_RE = re.compile(r"^(?:size:)?(>=|<=|>|<|=)\s*(\d+(?:\.\d+)?)\s*([kmgtp]?)(?:i?b)?$", re.IGNORECASE)
_EXT_GLOB_RE = re.compile(r"^\*\.([^*?\[\]/.]{1,16})$")
_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4, "p": 1024**5}
_TYPES = {"file": "f", "f": "f", "dir": "d", "d": "d", "directory": "d", "folder": "d",
          "link": "l", "l": "l", "symlink": "l", "other": "o", "o": "o"}  # fmt: skip
_SORTS = {
    "size": "total_size DESC, id",
    "name": "name COLLATE NOCASE, id",
    "mtime": "mtime_ns DESC, id",
}


@dataclass
class ParsedQuery:
    terms: list[str] = field(default_factory=list)
    globs: list[str] = field(default_factory=list)
    exts: set[str] = field(default_factory=set)
    types: set[str] = field(default_factory=set)
    sizes: list[tuple[str, int]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.terms or self.globs or self.exts or self.types or self.sizes)


def parse_size(number: str, unit: str) -> int:
    return int(float(number) * _UNITS[unit.lower()])


def parse_query(q: str) -> ParsedQuery:
    try:
        tokens = shlex.split(q)
    except ValueError:  # unbalanced quotes -> plain whitespace split
        tokens = q.replace('"', " ").split()
    pq = ParsedQuery()
    for tok in tokens:
        low = tok.lower()
        if m := _SIZE_RE.match(tok.replace(" ", "")):
            pq.sizes.append((m.group(1), parse_size(m.group(2), m.group(3))))
        elif low.startswith("ext:"):
            pq.exts.update(e.strip(". ").lower() for e in tok[4:].split(",") if e.strip(". "))
        elif low.startswith("type:"):
            kind = _TYPES.get(low[5:])
            if kind is None:
                raise Invalid(f"Unknown type '{tok[5:]}' (use file, dir, link or other)")
            pq.types.add(kind)
        elif m := _EXT_GLOB_RE.match(tok):
            pq.exts.add(m.group(1).lower())
        elif any(ch in tok for ch in "*?["):
            pq.globs.append(tok)
        elif tok:
            pq.terms.append(tok)
    return pq


def _fts_phrase(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _glob_literals(pattern: str) -> list[str]:
    """Literal runs of a glob, usable as FTS pre-filters."""
    return [p for p in re.split(r"\*|\?|\[[^\]]*\]", pattern) if len(p) >= 3]


def build_where(pq: ParsedQuery, case_sensitive: bool) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    params: list[Any] = []
    fts: list[str] = []
    for term in pq.terms:
        if len(term) >= 3:
            fts.append(_fts_phrase(term))
            if case_sensitive:
                where.append("instr(name, ?) > 0")
                params.append(term)
        elif case_sensitive:
            where.append("instr(name, ?) > 0")
            params.append(term)
        else:
            where.append("name LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(term)}%")
    for pattern in pq.globs:
        fts.extend(_fts_phrase(lit) for lit in _glob_literals(pattern))
        if case_sensitive:
            where.append("name GLOB ?")
            params.append(pattern)
        else:
            where.append("lower(name) GLOB ?")
            params.append(pattern.lower())
    if fts:
        where.insert(0, "id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)")
        params.insert(0, " AND ".join(fts))
    if pq.exts:
        where.append(f"ext IN ({','.join('?' * len(pq.exts))})")
        params.extend(sorted(pq.exts))
    if pq.types:
        where.append(f"entry_type IN ({','.join('?' * len(pq.types))})")
        params.extend(sorted(pq.types))
    for op, value in pq.sizes:
        where.append(f"total_size {op} ?")
        params.append(value)
    return where, params


def search(
    conn: sqlite3.Connection,
    q: str,
    *,
    root_ids: list[int],
    case_sensitive: bool = False,
    sort: str = "size",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    q = q.strip()
    if not q:
        raise Invalid("Enter a search term")
    if len(q) > 500:
        raise Invalid("Search query is too long")
    pq = parse_query(q)
    if pq.is_empty():
        raise Invalid("Enter a search term")
    if sort not in _SORTS:
        raise Invalid(f"Unknown sort '{sort}'")
    if not root_ids:
        return {"items": [], "total": 0, "total_capped": False, "took_ms": 0}
    limit = max(1, min(MAX_RESULTS, limit))
    where, params = build_where(pq, case_sensitive)
    where.insert(0, f"root_id IN ({','.join('?' * len(root_ids))})")
    params[0:0] = root_ids
    where.append("parent_id IS NOT NULL")
    clause = " AND ".join(where)

    started = time.monotonic()
    deadline = started + TIME_LIMIT_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        rows = conn.execute(
            f"SELECT {ENTRY_COLUMNS} FROM entries WHERE {clause} ORDER BY {_SORTS[sort]} LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        total = conn.execute(
            f"SELECT count(*) FROM (SELECT 1 FROM entries WHERE {clause} LIMIT {COUNT_CAP + 1})", params
        ).fetchone()[0]
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            raise Invalid("Search took too long; add more specific terms or filters") from exc
        if "fts5" in str(exc).lower():
            raise Invalid("Invalid search query") from exc
        raise
    finally:
        conn.set_progress_handler(None, 0)

    paths = display_paths(conn, {r["parent_id"] for r in rows})
    items = []
    for r in rows:
        item = entry_out(r)
        item["root_id"] = r["root_id"]
        parent = paths[r["parent_id"]]
        item["dir_path"] = parent
        item["path"] = (parent.rstrip("/") + "/" + r["name"]) if parent != "/" else "/" + r["name"]
        items.append(item)
    return {
        "items": items,
        "total": min(total, COUNT_CAP),
        "total_capped": total > COUNT_CAP,
        "took_ms": int((time.monotonic() - started) * 1000),
    }
