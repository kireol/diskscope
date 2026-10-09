from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.services.container import AppState

from .deps import get_state

router = APIRouter()


@router.get("/events")
async def events(state: AppState = Depends(get_state)) -> StreamingResponse:
    """Server-Sent Events: scan progress/completion, cache changes, jobs."""
    return StreamingResponse(
        state.bus.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
