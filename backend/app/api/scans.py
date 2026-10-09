from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.schemas import ScanRequest
from app.services.container import AppState
from app.services.errors import Conflict, Invalid, NotFound

from .deps import get_conn, get_state

router = APIRouter(prefix="/scans")


@router.get("")
def scans(
    history: int = Query(20, ge=0, le=200),
    state: AppState = Depends(get_state),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    roots = []
    for r in state.roots.list_rows(conn):
        roots.append({
            "root_id": r["id"],
            "name": r["name"],
            "enabled": bool(r["enabled"]),
            "scan_status": r["scan_status"],
            "scan_error": r["scan_error"],
            "last_scan_started": r["last_scan_started"],
            "last_scan_completed": r["last_scan_completed"],
            **state.scans.status(r["id"]),
        })  # fmt: skip
    rows = conn.execute(
        "SELECT h.*, r.name AS root_name FROM scan_history h JOIN roots r ON r.id = h.root_id ORDER BY h.started_at DESC LIMIT ?",
        (history,),
    ).fetchall()
    return {"roots": roots, "history": [dict(h) for h in rows], "scanner": state.scans.scanner_info()}


@router.post("", status_code=202)
def start_scan(
    body: ScanRequest,
    response: Response,
    state: AppState = Depends(get_state),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    if body.root_id is not None:
        root = state.roots.get(conn, body.root_id)
        if not root.enabled:
            raise Invalid("This root is disabled")
        entry_id = None
        if body.entry_id is not None:
            entry = conn.execute(
                "SELECT root_id, parent_id, entry_type, excluded FROM entries WHERE id = ?", (body.entry_id,)
            ).fetchone()
            if entry is None or entry["root_id"] != root.id:
                raise NotFound("Folder not found in this root")
            if entry["entry_type"] != "d" or entry["excluded"]:
                raise Invalid("Only folders can be rescanned")
            # Rescanning the top folder is a full scan of the root.
            entry_id = body.entry_id if entry["parent_id"] is not None else None
        result = state.scans.request(root.id, "folder" if entry_id is not None else "manual", force=body.force,
                                     entry_id=entry_id)  # fmt: skip
        if result == "already_running":
            raise Conflict("Scan already in progress", code="scan_in_progress")
        return {"results": {str(root.id): result}}
    results = {}
    for r in state.roots.list_rows(conn):
        if r["enabled"]:
            results[str(r["id"])] = state.scans.request(r["id"], "manual", force=body.force)
    return {"results": results}


@router.delete("/{root_id}")
def cancel_scan(
    root_id: int, state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)
) -> dict[str, Any]:
    state.roots.get(conn, root_id)
    return {"cancelled": state.scans.cancel(root_id)}
