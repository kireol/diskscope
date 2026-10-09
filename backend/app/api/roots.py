from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.filesystem.usage import disk_usage
from app.schemas import RootCreate, RootUpdate
from app.services import browse as browse_service
from app.services import stats as stats_service
from app.services.container import AppState

from .deps import get_conn, get_state

router = APIRouter(prefix="/roots")


def root_out(row: sqlite3.Row, state: AppState, *, usage: bool = True, scanner: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "path": row["path"],
        "enabled": bool(row["enabled"]),
        "allow_writes": bool(row["allow_writes"]),
        "scan_status": row["scan_status"],
        "scan_error": row["scan_error"],
        "last_scan_started": row["last_scan_started"],
        "last_scan_completed": row["last_scan_completed"],
        "top_id": row["top_id"],
        "total_size": row["total_size"] or 0,
        "file_count": row["file_count"] or 0,
        "dir_count": row["dir_count"] or 0,
        "error_count": row["error_count"] or 0,
        "indexed": row["top_id"] is not None and not row["pending"],
        "scan": state.scans.status(row["id"]),
        "next_scan_at": state.scans.next_scan_at(row, scanner),
        "usage": disk_usage(row["path"]) if usage and row["enabled"] else None,
    }


@router.get("")
def list_roots(state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    scanner = state.scans.scanner_info()
    return {"items": [root_out(r, state, scanner=scanner) for r in state.roots.list_rows(conn)], "scanner": scanner}


@router.post("", status_code=201)
def create_root(body: RootCreate, state: AppState = Depends(get_state)) -> dict[str, Any]:
    root_id = state.roots.create(body.name, body.path, enabled=body.enabled, allow_writes=body.allow_writes)
    if body.enabled:
        state.scans.request(root_id, "initial")
    state.bus.publish("roots_changed", {"root_id": root_id})
    with state.db.session() as conn:
        return root_out(state.roots.get_row(conn, root_id), state)


@router.get("/{root_id}")
def get_root(root_id: int, state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return root_out(state.roots.get_row(conn, root_id), state)


@router.patch("/{root_id}")
def update_root(root_id: int, body: RootUpdate, state: AppState = Depends(get_state)) -> dict[str, Any]:
    if body.path is not None or body.enabled is False:
        with state.db.session() as conn:
            current = state.roots.get(conn, root_id)
        if (body.path is not None and body.path != current.path) or body.enabled is False:
            state.scans.forget(root_id)
    path_changed = state.roots.update(
        root_id, name=body.name, path=body.path, enabled=body.enabled, allow_writes=body.allow_writes
    )
    with state.db.session() as conn:
        row = state.roots.get_row(conn, root_id)
    if (path_changed and row["enabled"]) or (body.enabled is True and row["top_id"] is None):
        state.scans.request(root_id, "initial")
    state.bus.publish("roots_changed", {"root_id": root_id})
    return root_out(row, state)


@router.delete("/{root_id}")
def delete_root(root_id: int, state: AppState = Depends(get_state)) -> dict[str, Any]:
    state.scans.forget(root_id)
    state.roots.delete(root_id)
    state.bus.publish("roots_changed", {"root_id": root_id, "deleted": True})
    return {"ok": True}


@router.get("/{root_id}/stats")
def root_stats(
    root_id: int, state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)
) -> dict[str, Any]:
    return stats_service.root_stats(conn, state.roots, root_id)


@router.get("/{root_id}/errors")
def root_errors(
    root_id: int,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    state: AppState = Depends(get_state),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    state.roots.get(conn, root_id)
    return browse_service.list_errors(conn, root_id, limit, offset)
