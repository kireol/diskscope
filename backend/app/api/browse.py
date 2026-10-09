from __future__ import annotations

import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from app.services import browse as browse_service
from app.services import search as search_service
from app.services.container import AppState
from app.services.errors import Forbidden

from .deps import get_conn, get_state

router = APIRouter()


@router.get("/browse")
def browse(
    root_id: int,
    dir_id: int | None = None,
    path: str | None = Query(None, max_length=8192),
    sort: Literal["name", "size", "files", "items", "mtime", "type"] = "size",
    order: Literal["asc", "desc"] = "desc",
    dirs_first: bool = False,
    limit: int = Query(250, ge=1, le=1000),
    cursor: str | None = Query(None, max_length=4096),
    direction: Literal["next", "prev"] = "next",
    focus: int | None = None,
    only_dirs: bool = False,
    state: AppState = Depends(get_state),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    root = state.roots.get(conn, root_id)
    if not root.enabled:
        raise Forbidden("This root is disabled")
    if cursor is None:
        # Opening a directory (not paging through it): re-list it first so what is shown is current.
        target = browse_service.target_dir(conn, root_id, entry_id=dir_id, path=path)
        if target is not None:
            state.refresher.refresh(root_id, root.path, target)
    result = browse_service.browse(
        conn, root_id, entry_id=dir_id, path=path, sort=sort, order=order, dirs_first=dirs_first,
        limit=limit, cursor=cursor, direction=direction, focus=focus, only_dirs=only_dirs,
    )  # fmt: skip
    result["root_id"] = root_id
    result["writable"] = root.allow_writes
    return result


@router.get("/entries/{entry_id}")
def entry(entry_id: int, state: AppState = Depends(get_state), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    details = browse_service.entry_details(conn, entry_id)
    root = state.roots.get(conn, details["root_id"])
    if not root.enabled:
        raise Forbidden("This root is disabled")
    details["writable"] = root.allow_writes
    return details


@router.get("/search")
def search(
    q: str = Query(..., max_length=500),
    root_id: int | None = None,
    case_sensitive: bool | None = None,
    sort: Literal["size", "name", "mtime"] = "size",
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=100_000),
    state: AppState = Depends(get_state),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    if case_sensitive is None:
        case_sensitive = state.settings.get().case_sensitive_search
    rows = state.roots.list_rows(conn)
    enabled = {r["id"]: r["name"] for r in rows if r["enabled"]}
    if root_id is not None:
        state.roots.get(conn, root_id)
        root_ids = [root_id] if root_id in enabled else []
    else:
        root_ids = list(enabled)
    result = search_service.search(
        conn, q, root_ids=root_ids, case_sensitive=case_sensitive, sort=sort, limit=limit, offset=offset
    )
    for item in result["items"]:
        item["root_name"] = enabled.get(item["root_id"], "")
    result["case_sensitive"] = case_sensitive
    return result
