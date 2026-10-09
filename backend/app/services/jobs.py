"""Background jobs for long-running file operations (copy/move)."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .errors import ServiceError
from .events import EventBus

log = logging.getLogger(__name__)

KEEP_FINISHED = 100


class JobCancelled(Exception):
    pass


@dataclass
class Job:
    kind: str
    description: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "queued"  # queued | running | done | failed | cancelled
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    bytes_total: int = 0
    bytes_done: int = 0
    items_total: int = 0
    items_done: int = 0
    current: str = ""
    error: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _bus: EventBus | None = field(default=None, repr=False)
    _last_emit: float = field(default=0.0, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "description": self.description, "status": self.status,
            "created_at": self.created_at, "finished_at": self.finished_at,
            "bytes_total": self.bytes_total, "bytes_done": self.bytes_done,
            "items_total": self.items_total, "items_done": self.items_done,
            "current": self.current, "error": self.error, "result": self.result,
        }  # fmt: skip

    def check(self) -> None:
        if self.cancel.is_set():
            raise JobCancelled()

    def advance(self, nbytes: int = 0, items: int = 0, current: str | None = None) -> None:
        self.bytes_done += nbytes
        self.items_done += items
        if current is not None:
            self.current = current
        now = time.monotonic()
        if self._bus is not None and now - self._last_emit >= 0.5:
            self._last_emit = now
            self._bus.publish("job", self.as_dict())


class JobManager:
    def __init__(self, bus: EventBus, workers: int = 2):
        self.bus = bus
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="diskscope-job")
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()

    def submit(self, kind: str, description: str, fn: Callable[[Job], dict[str, Any] | None]) -> Job:
        job = Job(kind, description, _bus=self.bus)
        with self._lock:
            self._jobs[job.id] = job
            finished = [j for j in self._jobs.values() if j.finished_at]
            for old in finished[:-KEEP_FINISHED]:
                self._jobs.pop(old.id, None)
        self.bus.publish("job", job.as_dict())
        self._pool.submit(self._run, job, fn)
        return job

    def _run(self, job: Job, fn: Callable[[Job], dict[str, Any] | None]) -> None:
        job.status = "running"
        self.bus.publish("job", job.as_dict())
        try:
            job.result = fn(job) or {}
            job.status = "done"
        except JobCancelled:
            job.status = "cancelled"
            job.error = "Cancelled"
        except ServiceError as exc:
            job.status = "failed"
            job.error = exc.message
        except OSError as exc:
            job.status = "failed"
            job.error = f"{exc.strerror or exc}"
            log.warning("job failed", extra={"job_id": job.id, "kind": job.kind, "error": str(exc)})
        except Exception:
            job.status = "failed"
            job.error = "Unexpected error (see server logs)"
            log.exception("job crashed", extra={"job_id": job.id, "kind": job.kind})
        job.finished_at = time.time()
        job.current = ""
        self.bus.publish("job", job.as_dict())

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.as_dict() for j in reversed(self._jobs.values())]

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.finished_at:
            return False
        job.cancel.set()
        return True

    def shutdown(self) -> None:
        for job in self._jobs.values():
            job.cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
