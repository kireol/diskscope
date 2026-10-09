"""Summary numbers for dashboard widgets (e.g. Homepage's ``customapi``).

Public router, but every request needs the widget API key (``X-API-Key``
header or ``Authorization: Bearer``) or a logged-in session. The response is
read-only summary data: no paths below the roots, no file names.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.filesystem.usage import disk_usage
from app.services import widget_key
from app.services.container import AppState

from .deps import get_conn, get_state

router = APIRouter()

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")


def _bytes(n: int) -> str:
    value = float(n)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def _count(n: int) -> str:
    for div, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if n >= div:
            return f"{n / div:.2f}".rstrip("0").rstrip(".") + suffix
    return str(n)


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat() if ts else None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "root"


def _authorized(request: Request, state: AppState) -> bool:
    key = request.headers.get("x-api-key")
    auth = request.headers.get("authorization", "")
    if not key and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
    if key:
        return widget_key.verify(state.db, key)
    return state.auth.authenticate(request) is not None


@router.get("/widget")
def widget(
    request: Request, state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)
) -> dict[str, Any]:
    if not _authorized(request, state):
        raise HTTPException(status_code=401, detail="Widget API key required (generate one with: python -m app.cli widget-key)")
    items: list[dict[str, Any]] = []
    scanner = state.scans.scanner_info()
    for row in state.roots.list_rows(conn):
        if not row["enabled"]:
            continue
        scanning = state.scans.status(row["id"])["state"] == "scanning"
        usage = disk_usage(row["path"])
        status = "scanning" if scanning else (row["scan_status"] or "never")
        size, files = row["total_size"] or 0, row["file_count"] or 0
        items.append({
            "name": row["name"],
            "total_size": size,
            "file_count": files,
            "dir_count": row["dir_count"] or 0,
            "error_count": row["error_count"] or 0,
            "status": status,
            "scanning": scanning,
            "last_scan": _iso(row["last_scan_completed"]),
            "next_scan": None if scanning else _iso(state.scans.next_scan_at(row, scanner)),
            "disk_used_pct": round(100 * usage["used"] / usage["total"], 1) if usage and usage["total"] else None,
            "disk_free": usage["free"] if usage else None,
            "label": f"{_bytes(size)} · {_count(files)} files" + ("" if status == "complete" else f" · {status}"),
        })  # fmt: skip
    completed = [i["last_scan"] for i in items if i["last_scan"]]
    upcoming = [i["next_scan"] for i in items if i["next_scan"]]
    return {
        "total_size": sum(i["total_size"] for i in items),
        "file_count": sum(i["file_count"] for i in items),
        "roots": len(items),
        "scanning": any(i["scanning"] for i in items),
        "scanner_online": scanner["online"],
        "last_scan": max(completed) if completed else None,
        "next_scan": min(upcoming) if upcoming else None,
        "items": items,
        "by_name": {_slug(i["name"]): i for i in items},
    }
