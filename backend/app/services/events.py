"""In-process event bus feeding the Server-Sent Events endpoint.

Publishers may be background threads (scanner, jobs); delivery is marshalled
onto the asyncio loop. Each subscriber has a bounded queue: a client that
stops reading loses events instead of growing memory without bound, and
gets a ``resync`` event telling it to reload its view.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

log = logging.getLogger(__name__)

QUEUE_SIZE = 256


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: set[asyncio.Queue[str]] = set()
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        """Thread-safe publish."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        message = f"event: {event}\ndata: {json.dumps(data, default=str, separators=(',', ':'))}\n\n"
        try:
            loop.call_soon_threadsafe(self._dispatch, message)
        except RuntimeError:  # loop shutting down
            pass

    def _dispatch(self, message: str) -> None:
        for queue in list(self._subs):
            if queue.full():
                # Drop backlog and ask the client to resync from the API.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(f"event: resync\ndata: {json.dumps({'ts': time.time()})}\n\n")
            else:
                queue.put_nowait(message)

    async def stream(self, heartbeat: float = 15.0) -> AsyncIterator[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subs.add(queue)
        try:
            yield f"event: hello\ndata: {json.dumps({'ts': time.time()})}\n\n"
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=heartbeat)
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subs.discard(queue)
