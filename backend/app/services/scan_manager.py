"""Web-side view of scanning: queue requests, read status, relay events.

Scans do not run here. They run in :class:`~app.services.scan_worker.ScanWorker`,
either on a thread of the web process (``DISKSCOPE_SCANNER_MODE=embedded``)
or as a separate service (``python -m app.cli scanner``). The two sides only
share the database:

* ``scan_jobs`` holds one row per queued or running root. The web side
  inserts rows and sets ``cancel``; the worker claims rows, writes progress
  and deletes the row when the scan ends. A root can be queued at most once,
  so repeated "Refresh Now" clicks never pile up duplicate scans.
* ``scanner_lease`` holds the worker's heartbeat, so the UI can tell when no
  scanner is running.

:class:`ScanEventWatcher` polls those tables (plus ``scan_history``) and
publishes the same live events the UI has always received.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from app.db.connection import Database, transaction

from .events import EventBus
from .settings_service import SettingsService

log = logging.getLogger(__name__)

# A scanner that has not written a heartbeat for this long is considered gone.
LEASE_TTL_SECONDS = 30.0


class ScanManager:
    def __init__(self, db: Database, settings: SettingsService):
        self.db = db
        self.settings = settings
        # Set by an in-process worker so new jobs start without waiting for its poll.
        self.wake: Callable[[], None] | None = None

    # ----------------------------------------------------------------- queue

    def request(self, root_id: int, trigger: str = "manual", force: bool = False, entry_id: int | None = None) -> str:
        """Queue a scan (of the whole root, or only the subtree at ``entry_id``).

        Returns 'queued', 'already_running' or 'already_queued'.
        """
        now = time.time()
        with self.db.session() as conn, transaction(conn):
            row = conn.execute("SELECT state FROM scan_jobs WHERE root_id = ?", (root_id,)).fetchone()
            if row is not None:
                return "already_running" if row["state"] == "scanning" else "already_queued"
            conn.execute(
                "INSERT INTO scan_jobs (root_id, state, trigger, force, queued_at, updated_at, entry_id) "
                "VALUES (?, 'queued', ?, ?, ?, ?, ?)",
                (root_id, trigger, int(force), now, now, entry_id),
            )
            if entry_id is None:
                conn.execute("UPDATE roots SET scan_status = 'queued' WHERE id = ?", (root_id,))
        if self.wake is not None:
            self.wake()
        return "queued"

    def cancel(self, root_id: int) -> bool:
        with self.db.session() as conn, transaction(conn):
            row = conn.execute("SELECT state FROM scan_jobs WHERE root_id = ?", (root_id,)).fetchone()
            if row is None:
                return False
            if row["state"] == "queued":
                conn.execute("DELETE FROM scan_jobs WHERE root_id = ?", (root_id,))
                conn.execute("UPDATE roots SET scan_status = 'cancelled' WHERE id = ?", (root_id,))
            else:
                conn.execute("UPDATE scan_jobs SET cancel = 1 WHERE root_id = ?", (root_id,))
        return True

    def forget(self, root_id: int, timeout: float = 30.0) -> None:
        """Cancel any scan of a root that is being deleted/re-pointed and wait for it to stop."""
        self.cancel(root_id)
        deadline = time.time() + timeout
        while self.is_active(root_id) and time.time() < deadline:
            time.sleep(0.05)
        with self.db.session() as conn:
            conn.execute("DELETE FROM scan_jobs WHERE root_id = ?", (root_id,))

    # ---------------------------------------------------------------- status

    def is_active(self, root_id: int) -> bool:
        with self.db.session() as conn:
            return conn.execute("SELECT 1 FROM scan_jobs WHERE root_id = ?", (root_id,)).fetchone() is not None

    def status(self, root_id: int) -> dict[str, Any]:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT state, trigger, progress_json, entry_id FROM scan_jobs WHERE root_id = ?", (root_id,)
            ).fetchone()
        if row is None:
            return {"state": "idle", "trigger": None, "progress": None, "entry_id": None}
        progress = json.loads(row["progress_json"]) if row["progress_json"] and row["state"] == "scanning" else None
        return {"state": row["state"], "trigger": row["trigger"], "progress": progress, "entry_id": row["entry_id"]}

    def scanner_info(self) -> dict[str, Any]:
        """Whether a scanner process is alive (fresh heartbeat) and running the scheduler."""
        with self.db.session() as conn:
            row = conn.execute("SELECT owner, pid, host, started_at, heartbeat_at, scheduling FROM scanner_lease").fetchone()
        now = time.time()
        online = row is not None and row["owner"] is not None and now - row["heartbeat_at"] < LEASE_TTL_SECONDS
        return {
            "online": online,
            "scheduling": bool(online and row["scheduling"]),
            "last_seen": row["heartbeat_at"] if row is not None and row["heartbeat_at"] else None,
            "pid": row["pid"] if online else None,
            "host": row["host"] if online else None,
        }

    def next_scan_at(self, row: Any, scanner: dict[str, Any] | None = None) -> float | None:
        """When the scheduler will next queue an automatic scan of this root.

        ``None`` when automatic scans are off, the root is disabled or no
        scanner is running its scheduler. An overdue root reports "now": it
        is picked up on the next tick, or waits behind a running scan.
        """
        cfg = self.settings.get()
        scanner = scanner if scanner is not None else self.scanner_info()
        if not (scanner["scheduling"] and cfg.auto_scan_enabled and row["enabled"]):
            return None
        now = time.time()
        if row["last_scan_started"] is None:
            return now
        return max(now, row["last_scan_started"] + cfg.scan_interval_seconds)


class ScanEventWatcher:
    """Turns scan_jobs / scan_history changes into live UI events.

    Emits ``scan_queued``, ``scan_started``, ``scan_progress`` and
    ``scan_finished`` exactly as the in-process scanner used to. Finished
    scans are detected from ``scan_history``, so a scan that starts and ends
    between two polls is still reported.
    """

    def __init__(self, db: Database, bus: EventBus, interval: float = 0.5):
        self.db = db
        self.bus = bus
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._jobs: dict[int, sqlite3.Row] = {}
        self._hist_max = 0
        self._running: set[int] = set()

    def start(self) -> None:
        self._seed()
        self._thread = threading.Thread(target=self._loop, name="diskscope-scan-events", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _seed(self) -> None:
        with self.db.session() as conn:
            self._jobs = {r["root_id"]: r for r in conn.execute("SELECT root_id, state, trigger, progress_json FROM scan_jobs")}
            self._hist_max = conn.execute("SELECT COALESCE(MAX(id), 0) FROM scan_history").fetchone()[0]
            self._running = {r[0] for r in conn.execute("SELECT id FROM scan_history WHERE status = 'running'")}

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.poll()
            except sqlite3.Error:
                log.exception("scan event watcher poll failed")

    def poll(self) -> None:
        with self.db.session() as conn:
            jobs = {r["root_id"]: r for r in conn.execute("SELECT root_id, state, trigger, progress_json FROM scan_jobs")}
            marks = ",".join("?" * len(self._running))
            hist = conn.execute(
                "SELECT id, root_id, trigger, status, message, changes FROM scan_history "
                f"WHERE id > ? {f'OR id IN ({marks})' if marks else ''} ORDER BY id",
                (self._hist_max, *self._running),
            ).fetchall()
        ended: set[int] = set()
        for h in hist:
            if h["id"] > self._hist_max:
                self._hist_max = h["id"]
                self.bus.publish("scan_started", {"root_id": h["root_id"], "trigger": h["trigger"]})
                if h["status"] == "running":
                    self._running.add(h["id"])
                    continue
            if h["status"] != "running":
                self._running.discard(h["id"])
                ended.add(h["root_id"])
                self.bus.publish(
                    "scan_finished",
                    {"root_id": h["root_id"], "status": h["status"], "message": h["message"], "changes": h["changes"]},
                )
        for root_id, job in jobs.items():
            prev = self._jobs.get(root_id)
            if job["state"] == "queued" and (prev is None or prev["state"] != "queued"):
                self.bus.publish("scan_queued", {"root_id": root_id, "trigger": job["trigger"]})
            if (
                job["state"] == "scanning"
                and job["progress_json"]
                and (prev is None or prev["progress_json"] != job["progress_json"])
            ):
                self.bus.publish("scan_progress", json.loads(job["progress_json"]))
        for root_id, prev in self._jobs.items():
            if (
                root_id not in jobs
                and prev["state"] == "queued"
                and root_id not in ended
                and not any(h["root_id"] == root_id for h in hist)
            ):
                # Removed while still queued: cancelled before it started.
                self.bus.publish("scan_finished", {"root_id": root_id, "status": "cancelled", "message": None, "changes": 0})
        self._jobs = jobs
