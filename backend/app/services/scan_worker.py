"""The process that runs scans: queue consumer, scheduler, heartbeat.

Runs either on a thread of the web process (``DISKSCOPE_SCANNER_MODE=embedded``,
the default) or on its own (``python -m app.cli scanner``) so that scans
survive web-server restarts and do not compete with it for the Python GIL.
It talks to the web side only through the database (see scan_manager.py).

* Exactly one worker holds ``scanner_lease`` at a time; another one waits
  until the lease is released or its heartbeat goes stale.
* Scans run one at a time, which keeps SQLite write contention and I/O
  pressure predictable. Each scan uses its own bounded listing pool.
* A heartbeat thread refreshes the lease, publishes progress into
  ``scan_jobs`` and relays cancel requests into the running scan.
* A scan interrupted by shutdown is put back in the queue and resumes (as a
  fresh incremental scan) the next time a worker starts.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.db.connection import Database, transaction
from app.scanner import ScanAborted, ScanCancelled, Scanner, ScanProgress

from .scan_manager import LEASE_TTL_SECONDS, ScanManager
from .settings_service import SettingsService

log = logging.getLogger(__name__)

HISTORY_KEEP = 50
HEARTBEAT_SECONDS = 5.0
PROGRESS_SECONDS = 1.0


@dataclass
class _Job:
    root_id: int
    trigger: str
    force: bool
    entry_id: int | None = None


@dataclass
class _Current:
    root_id: int
    cancel: threading.Event = field(default_factory=threading.Event)
    progress: dict[str, Any] | None = None
    written: dict[str, Any] | None = None


class ScanWorker:
    def __init__(self, db: Database, settings: SettingsService, *, schedule: bool = True,
                 tick: float = 30.0, poll: float = 1.0):  # fmt: skip
        self.db = db
        self.settings = settings
        self.schedule = schedule
        self.tick = tick
        self.poll = poll
        self.queue = ScanManager(db, settings)
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._current: _Current | None = None
        self._has_lease = False
        self._thread: threading.Thread | None = None
        self._beat_thread: threading.Thread | None = None

    # ------------------------------------------------------------- lifecycle

    def start_thread(self) -> None:
        """Run in the background of the current process (embedded mode)."""
        self._thread = threading.Thread(target=self.run, name="diskscope-scan", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        self._wake.set()
        cur = self._current
        if cur is not None:
            cur.cancel.set()
        for t in (self._thread, self._beat_thread):
            if t is not None and t is not threading.current_thread():
                t.join(timeout)

    def run(self) -> None:
        """Blocking main loop; returns after :meth:`stop`."""
        self._beat_thread = threading.Thread(target=self._beat_loop, name="diskscope-scan-heartbeat", daemon=True)
        self._beat_thread.start()
        waiting_logged = False
        while not self._stop.is_set() and not self._acquire():
            if not waiting_logged:
                log.warning("another scanner holds the lease; waiting for it to stop")
                waiting_logged = True
            self._stop.wait(5.0)
        if self._stop.is_set():
            return
        log.info("scanner started", extra={"owner": self.owner, "scheduling": self.schedule})
        try:
            self._recover()
            last_tick = 0.0
            if self.schedule:
                self.schedule_due(startup=True)
                last_tick = time.monotonic()
            while not self._stop.is_set():
                self.settings.invalidate()  # pick up changes made through the web UI
                job = self._claim()
                if job is not None:
                    try:
                        self._run(job)
                    except Exception:  # never let the worker die
                        log.exception("scan worker failure", extra={"root_id": job.root_id})
                    continue
                if self.schedule and time.monotonic() - last_tick >= self.tick:
                    try:
                        self.schedule_due()
                    except Exception:
                        log.exception("scheduler tick failed")
                    last_tick = time.monotonic()
                    continue
                self._wake.wait(self.poll)
                self._wake.clear()
        finally:
            self._release()
            log.info("scanner stopped", extra={"owner": self.owner})

    # ----------------------------------------------------------------- lease

    def _acquire(self) -> bool:
        now = time.time()
        with self.db.session() as conn:
            conn.execute("INSERT OR IGNORE INTO scanner_lease (id) VALUES (1)")
            cur = conn.execute(
                "UPDATE scanner_lease SET owner = ?, pid = ?, host = ?, started_at = ?, heartbeat_at = ?, scheduling = ? "
                "WHERE id = 1 AND (owner IS NULL OR owner = ? OR heartbeat_at < ?)",
                (self.owner, os.getpid(), socket.gethostname(), now, now, int(self.schedule), self.owner,
                 now - LEASE_TTL_SECONDS),
            )  # fmt: skip
        self._has_lease = cur.rowcount == 1
        return self._has_lease

    def _release(self) -> None:
        if not self._has_lease:
            return
        try:
            with self.db.session() as conn:
                conn.execute(
                    "UPDATE scanner_lease SET owner = NULL, heartbeat_at = 0, scheduling = 0 WHERE id = 1 AND owner = ?",
                    (self.owner,),
                )
        except sqlite3.Error:
            log.exception("failed to release scanner lease")
        self._has_lease = False

    def _beat_loop(self) -> None:
        last_beat = 0.0
        while not self._stop.wait(PROGRESS_SECONDS):
            try:
                cur = self._current
                if cur is not None:
                    self._sync_job(cur)
                if self._has_lease and time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                    last_beat = time.monotonic()
                    with self.db.session() as conn:
                        n = conn.execute(
                            "UPDATE scanner_lease SET heartbeat_at = ? WHERE id = 1 AND owner = ?", (time.time(), self.owner)
                        ).rowcount
                    if n == 0:
                        log.error("scanner lease was taken over by another process; stopping")
                        self._has_lease = False
                        self.stop(timeout=0)
            except sqlite3.Error:
                log.exception("scanner heartbeat failed")

    def _sync_job(self, cur: _Current) -> None:
        """Publish progress for the running scan and pick up cancel requests."""
        with self.db.session() as conn:
            progress = cur.progress
            if progress is not None and progress is not cur.written:
                conn.execute(
                    "UPDATE scan_jobs SET progress_json = ?, updated_at = ? WHERE root_id = ?",
                    (json.dumps(progress), time.time(), cur.root_id),
                )
                cur.written = progress
            row = conn.execute("SELECT cancel FROM scan_jobs WHERE root_id = ?", (cur.root_id,)).fetchone()
        if row is None or row["cancel"]:
            cur.cancel.set()  # cancelled, or the root was deleted

    # ----------------------------------------------------------------- queue

    def _recover(self) -> None:
        """Clean up after a scanner that died mid-scan (no worker holds those jobs now)."""
        now = time.time()
        with self.db.session() as conn, transaction(conn):
            conn.execute(
                "UPDATE roots SET scan_status = 'interrupted', scan_error = 'The scanner stopped during the scan' "
                "WHERE id IN (SELECT root_id FROM scan_jobs WHERE state = 'scanning') "
                "OR (scan_status IN ('scanning', 'queued') AND id NOT IN (SELECT root_id FROM scan_jobs))"
            )
            conn.execute("DELETE FROM scan_jobs WHERE state = 'scanning'")
            conn.execute("UPDATE scan_history SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (now,))

    def _claim(self) -> _Job | None:
        with self.db.session() as conn, transaction(conn):
            row = conn.execute(
                "SELECT j.root_id, j.trigger, j.force, j.entry_id FROM scan_jobs j JOIN roots r ON r.id = j.root_id "
                "WHERE j.state = 'queued' ORDER BY j.queued_at LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            now = time.time()
            conn.execute(
                "UPDATE scan_jobs SET state = 'scanning', started_at = ?, updated_at = ?, progress_json = NULL, cancel = 0 "
                "WHERE root_id = ?",
                (now, now, row["root_id"]),
            )
        return _Job(row["root_id"], row["trigger"], bool(row["force"]), row["entry_id"])

    def schedule_due(self, *, startup: bool = False) -> list[int]:
        """Queue scans for roots that are due. Returns queued root ids."""
        cfg = self.settings.get()
        now = time.time()
        queued: list[int] = []
        with self.db.session() as conn:
            rows = conn.execute("SELECT id, enabled, last_scan_started, last_scan_completed, scan_status FROM roots").fetchall()
        for row in rows:
            if not row["enabled"]:
                continue
            never = row["last_scan_completed"] is None and row["scan_status"] not in ("error",)
            interrupted = row["scan_status"] == "interrupted"
            due = cfg.auto_scan_enabled and (
                row["last_scan_started"] is None or now - row["last_scan_started"] >= cfg.scan_interval_seconds
            )
            if (startup and (never or interrupted)) or due or (never and row["last_scan_started"] is None):
                trigger = "startup" if startup else ("initial" if never else "auto")
                if self.queue.request(row["id"], trigger) == "queued":
                    queued.append(row["id"])
        return queued

    # ------------------------------------------------------------------ scan

    def _set_root_status(self, root_id: int, status: str, *, error: str | None = None, keep_error: bool = False,
                         started: float | None = None, completed: float | None = None) -> None:  # fmt: skip
        sets = ["scan_status = ?"]
        params: list[Any] = [status]
        if not keep_error:
            sets.append("scan_error = ?")
            params.append(error)
        if started is not None:
            sets.append("last_scan_started = ?")
            params.append(started)
        if completed is not None:
            sets.append("last_scan_completed = ?")
            params.append(completed)
        try:
            with self.db.session() as conn:
                conn.execute(f"UPDATE roots SET {', '.join(sets)} WHERE id = ?", (*params, root_id))
        except sqlite3.Error:
            log.exception("failed to update root scan status", extra={"root_id": root_id})

    def _run(self, job: _Job) -> None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, name, path, enabled, scan_status, scan_error FROM roots WHERE id = ?", (job.root_id,)
            ).fetchone()
            if row is None:
                conn.execute("DELETE FROM scan_jobs WHERE root_id = ?", (job.root_id,))
                return
            started = time.time()
            history_id = int(
                conn.execute(
                    "INSERT INTO scan_history (root_id, trigger, started_at, status) VALUES (?, ?, ?, 'running')",
                    (job.root_id, job.trigger, started),
                ).lastrowid
                or 0
            )
        cfg = self.settings.get()
        cur = _Current(job.root_id)
        self._current = cur
        folder = job.entry_id is not None
        # A folder rescan is not a scan of the root: it leaves the root's schedule and last-scan times alone.
        self._set_root_status(job.root_id, "scanning", keep_error=True, started=None if folder else started)
        log.info("scan started", extra={"root_id": job.root_id, "root_name": row["name"], "trigger": job.trigger,
                                        "entry_id": job.entry_id})  # fmt: skip

        def on_progress(p: ScanProgress) -> None:
            cur.progress = p.as_dict()  # written to scan_jobs by the heartbeat thread

        scanner = Scanner(
            self.db, job.root_id, row["path"], threads=cfg.scan_threads, exclude=cfg.exclude_patterns,
            progress=on_progress, cancel=cur.cancel,
        )  # fmt: skip
        status, message = "complete", None
        progress = scanner.progress
        try:
            progress = scanner.scan_dir(job.entry_id) if job.entry_id is not None else scanner.scan(force=job.force)
            if progress.errors:
                status = "partial"
                message = f"{progress.errors:,} entries could not be read"
        except ScanCancelled:
            if self._stop.is_set():
                status, message = "interrupted", "The scanner stopped during the scan; it will resume on restart"
            else:
                status, message = "cancelled", "Scan cancelled"
        except ScanAborted as exc:
            status, message = "error", str(exc)
        except sqlite3.OperationalError as exc:
            status = "error"
            message = "Database disk is full" if "full" in str(exc).lower() else "Database error during scan"
            log.exception("database error during scan", extra={"root_id": job.root_id})
        except OSError as exc:
            status, message = "error", f"Filesystem error: {exc.strerror or exc}"
            log.exception("filesystem error during scan", extra={"root_id": job.root_id})
        except Exception:
            status, message = "error", "Unexpected error during scan (see server logs)"
            log.exception("unexpected scan failure", extra={"root_id": job.root_id})
        finally:
            self._current = None

        finished = time.time()
        if status in ("complete", "partial"):
            self._update_stats(job.root_id)
        if status == "interrupted":
            self._set_root_status(job.root_id, "queued", keep_error=folder)
        elif folder:
            # Failures are reported through scan_history / the scan_finished event, not as the root's status.
            self._set_root_status(job.root_id, row["scan_status"], error=row["scan_error"])
        else:
            self._set_root_status(
                job.root_id, status,
                error=message if status != "complete" else None,
                completed=finished if status in ("complete", "partial") else None,
            )  # fmt: skip
        try:
            with self.db.session() as conn, transaction(conn):
                conn.execute(
                    "UPDATE scan_history SET finished_at=?, status=?, files=?, dirs=?, errors=?, bytes=?, changes=?, message=? "
                    "WHERE id=?",
                    (finished, status, progress.files, progress.dirs, progress.errors, progress.bytes,
                     progress.changes, message, history_id),
                )  # fmt: skip
                conn.execute(
                    "DELETE FROM scan_history WHERE root_id = ? AND id NOT IN "
                    "(SELECT id FROM scan_history WHERE root_id = ? ORDER BY started_at DESC LIMIT ?)",
                    (job.root_id, job.root_id, HISTORY_KEEP),
                )
                if status == "interrupted":
                    # Shutting down: put the job back so the next worker resumes it.
                    conn.execute(
                        "UPDATE scan_jobs SET state = 'queued', progress_json = NULL, cancel = 0 WHERE root_id = ?",
                        (job.root_id,),
                    )
                else:
                    conn.execute("DELETE FROM scan_jobs WHERE root_id = ?", (job.root_id,))
            with self.db.session() as conn:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                conn.execute("PRAGMA optimize")
        except sqlite3.Error:
            log.exception("failed to record scan history", extra={"root_id": job.root_id})
        log.info(
            "scan finished",
            extra={"root_id": job.root_id, "status": status, "duration_s": round(finished - started, 2),
                   "files": progress.files, "dirs": progress.dirs, "errors": progress.errors,
                   "changes": progress.changes, "detail": message},
        )  # fmt: skip

    def _update_stats(self, root_id: int) -> None:
        """Precompute the per-extension breakdown shown in the UI."""
        try:
            with self.db.session() as conn:
                top = conn.execute(
                    "SELECT total_size, file_count FROM entries WHERE root_id = ? AND parent_id IS NULL", (root_id,)
                ).fetchone()
                rows = conn.execute(
                    "SELECT ext, count(*) AS n, sum(total_size) AS size FROM entries "
                    "WHERE root_id = ? AND ext <> '' GROUP BY ext ORDER BY size DESC",
                    (root_id,),
                ).fetchall()
                total_n = sum(r["n"] for r in rows)
                total_size = sum(r["size"] or 0 for r in rows)
                exts = [{"ext": r["ext"], "files": r["n"], "size": r["size"] or 0} for r in rows[:24]]
                if len(rows) > 24:
                    exts.append({"ext": "(other)", "files": sum(r["n"] for r in rows[24:]),
                                 "size": sum(r["size"] or 0 for r in rows[24:])})  # fmt: skip
                if top is not None:
                    no_ext_files = max(0, top["file_count"] - total_n)
                    if no_ext_files:
                        exts.append({"ext": "(none)", "files": no_ext_files, "size": max(0, top["total_size"] - total_size)})
                exts.sort(key=lambda e: e["size"], reverse=True)
                conn.execute(
                    "UPDATE roots SET stats_json = ? WHERE id = ?",
                    (json.dumps({"extensions": exts, "computed_at": time.time()}), root_id),
                )
        except sqlite3.Error:
            log.exception("failed to compute root statistics", extra={"root_id": root_id})
