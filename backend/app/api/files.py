from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.auth import User
from app.filesystem import download
from app.filesystem.paths import resolve, verify_on_disk
from app.schemas import DeleteRequest, MkdirRequest, RenameRequest, TransferRequest
from app.services.container import AppState
from app.services.errors import Conflict, Forbidden, Invalid, NotFound

from .deps import actor, current_user, get_state

router = APIRouter()
log = logging.getLogger("app.fileops")

_DOWNLOAD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cache-Control": "no-store",
}


@router.post("/files/delete")
def delete(body: DeleteRequest, request: Request, state: AppState = Depends(get_state),
           user: User = Depends(current_user)) -> dict[str, Any]:  # fmt: skip
    if not body.confirm:
        raise Invalid("Deletion must be confirmed (confirm: true)")
    return state.ops.delete(body.entry_ids, recursive=body.recursive, actor=actor(user, request))


@router.post("/files/rename")
def rename(body: RenameRequest, request: Request, state: AppState = Depends(get_state),
           user: User = Depends(current_user)) -> dict[str, Any]:  # fmt: skip
    return state.ops.rename(body.entry_id, body.new_name, overwrite=body.overwrite, actor=actor(user, request))


@router.post("/files/move", status_code=202)
def move(body: TransferRequest, request: Request, state: AppState = Depends(get_state),
         user: User = Depends(current_user)) -> dict[str, Any]:  # fmt: skip
    if body.new_name is not None:
        raise Invalid("Use rename to change a name")
    job = state.ops.move(body.entry_ids, body.dest_id, overwrite=body.overwrite, actor=actor(user, request))
    return job.as_dict()


@router.post("/files/copy", status_code=202)
def copy(body: TransferRequest, request: Request, state: AppState = Depends(get_state),
         user: User = Depends(current_user)) -> dict[str, Any]:  # fmt: skip
    job = state.ops.copy(body.entry_ids, body.dest_id, overwrite=body.overwrite, actor=actor(user, request),
                         new_name=body.new_name)  # fmt: skip
    return job.as_dict()


@router.post("/directories", status_code=201)
def mkdir(body: MkdirRequest, request: Request, state: AppState = Depends(get_state),
          user: User = Depends(current_user)) -> dict[str, Any]:  # fmt: skip
    return state.ops.mkdir(body.parent_id, body.name, actor=actor(user, request))


@router.get("/files/download")
def download_entry(entry_id: int, request: Request, state: AppState = Depends(get_state),
                   user: User = Depends(current_user)) -> StreamingResponse:  # fmt: skip
    if not state.settings.get().downloads_enabled:
        raise Forbidden("Downloads are disabled in Settings")
    with state.db.session() as conn:
        res = resolve(conn, state.roots, entry_id, writable=False)
    verify_on_disk(res)
    name = res.row["name"] or res.root.name
    etype = res.row["entry_type"]
    log.info("download", extra={"actor": actor(user, request), "path": res.path})
    if etype == "f":
        try:
            fd, size = download.open_file(res.path)
        except OSError as exc:
            raise Conflict(f"Cannot read file: {exc.strerror or exc}") from exc
        headers = {**_DOWNLOAD_HEADERS, "Content-Disposition": download.content_disposition(name),
                   "Content-Length": str(size)}  # fmt: skip
        return StreamingResponse(download.iter_fd(fd), media_type="application/octet-stream", headers=headers)
    if etype == "d":
        if not os.access(res.path, os.R_OK | os.X_OK):
            raise Conflict("Directory is not readable")
        headers = {**_DOWNLOAD_HEADERS, "Content-Disposition": download.content_disposition(f"{name}.tar")}
        return StreamingResponse(download.iter_tar(res.path, name), media_type="application/x-tar", headers=headers)
    raise Invalid("Only files and directories can be downloaded")


@router.get("/jobs")
def jobs(state: AppState = Depends(get_state)) -> dict[str, Any]:
    return {"items": state.jobs.list()}


@router.get("/jobs/{job_id}")
def job(job_id: str, state: AppState = Depends(get_state)) -> dict[str, Any]:
    found = state.jobs.get(job_id)
    if found is None:
        raise NotFound("Job not found")
    return found.as_dict()


@router.delete("/jobs/{job_id}")
def cancel_job(job_id: str, state: AppState = Depends(get_state)) -> dict[str, Any]:
    return {"cancelled": state.jobs.cancel(job_id)}
