"""The scan queue shared by the web side (ScanManager) and the scanner (ScanWorker)."""

from __future__ import annotations

import time
from typing import Any

import pytest

from app.config import Config
from app.services.scan_manager import ScanEventWatcher, ScanManager
from app.services.scan_worker import ScanWorker
from app.services.settings_service import SettingsService
from tests.conftest import add_root, make_file, rows_by_path


class RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, data: dict[str, Any]) -> None:
        self.events.append((event, data))

    def names(self) -> list[str]:
        return [e for e, _ in self.events]


@pytest.fixture
def settings(db, tmp_path):
    return SettingsService(db, Config(data_dir=tmp_path))


def wait_for(cond, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met")


def root_row(db, rid):
    with db.session() as conn:
        return conn.execute("SELECT * FROM roots WHERE id = ?", (rid,)).fetchone()


def test_jobs_wait_for_a_scanner_and_run_when_one_starts(db, fsroot, settings):
    make_file(fsroot / "a.bin", 10)
    rid = add_root(db, fsroot)
    queue = ScanManager(db, settings)
    assert queue.scanner_info()["online"] is False
    assert queue.request(rid) == "queued"
    assert queue.request(rid) == "already_queued"
    assert queue.status(rid)["state"] == "queued" and root_row(db, rid)["scan_status"] == "queued"

    worker = ScanWorker(db, settings, schedule=False, poll=0.05)
    worker.start_thread()
    try:
        wait_for(lambda: not queue.is_active(rid))
        assert root_row(db, rid)["scan_status"] == "complete"
        assert rows_by_path(db, rid)["/"]["total_size"] == 10
        info = queue.scanner_info()
        assert info["online"] is True and info["scheduling"] is False
    finally:
        worker.stop()
    assert queue.scanner_info()["online"] is False  # lease released on clean stop


def test_only_one_scanner_holds_the_lease(db, settings):
    first = ScanWorker(db, settings, schedule=False)
    second = ScanWorker(db, settings, schedule=False)
    assert first._acquire() is True
    assert second._acquire() is False
    first._release()
    assert second._acquire() is True
    second._release()


def test_stale_lease_is_taken_over(db, settings):
    with db.session() as conn:
        conn.execute("UPDATE scanner_lease SET owner = 'dead:1:x', heartbeat_at = ?", (time.time() - 3600,))
    worker = ScanWorker(db, settings, schedule=False)
    assert worker._acquire() is True
    worker._release()


def test_recovers_a_scan_left_behind_by_a_crashed_scanner(db, fsroot, settings):
    make_file(fsroot / "a.bin", 10)
    rid = add_root(db, fsroot)
    with db.session() as conn:
        conn.execute(
            "INSERT INTO scan_jobs (root_id, state, trigger, queued_at, updated_at) VALUES (?, 'scanning', 'auto', 0, 0)", (rid,)
        )
        conn.execute("INSERT INTO scan_history (root_id, trigger, started_at, status) VALUES (?, 'auto', 0, 'running')", (rid,))
        conn.execute("UPDATE roots SET scan_status = 'scanning' WHERE id = ?", (rid,))
    worker = ScanWorker(db, settings, schedule=True, tick=3600, poll=0.05)
    worker.start_thread()
    try:
        queue = ScanManager(db, settings)
        wait_for(lambda: root_row(db, rid)["scan_status"] == "complete" and not queue.is_active(rid))
        with db.session() as conn:
            statuses = [r[0] for r in conn.execute("SELECT status FROM scan_history WHERE root_id = ? ORDER BY id", (rid,))]
        assert statuses == ["interrupted", "complete"]
    finally:
        worker.stop()


def test_shutdown_mid_scan_requeues_the_job(db, fsroot, settings, monkeypatch):
    make_file(fsroot / "a.bin", 10)
    rid = add_root(db, fsroot)
    worker = ScanWorker(db, settings, schedule=False)
    queue = ScanManager(db, settings)
    queue.request(rid)
    job = worker._claim()
    assert job is not None

    from app.scanner import ScanCancelled, Scanner

    def cancelled_scan(self, force=False):
        worker._stop.set()  # the worker is shutting down while this scan runs
        raise ScanCancelled()

    monkeypatch.setattr(Scanner, "scan", cancelled_scan)
    worker._run(job)
    assert queue.status(rid)["state"] == "queued"
    assert root_row(db, rid)["scan_status"] == "queued"
    with db.session() as conn:
        assert conn.execute("SELECT status FROM scan_history WHERE root_id = ?", (rid,)).fetchone()[0] == "interrupted"


def test_cancel_running_scan_sets_flag_and_queued_scan_is_removed(db, fsroot, settings):
    rid = add_root(db, fsroot)
    queue = ScanManager(db, settings)
    assert queue.cancel(rid) is False
    queue.request(rid)
    assert queue.cancel(rid) is True and not queue.is_active(rid)
    assert root_row(db, rid)["scan_status"] == "cancelled"
    queue.request(rid)
    ScanWorker(db, settings, schedule=False)._claim()
    assert queue.cancel(rid) is True
    with db.session() as conn:
        assert conn.execute("SELECT cancel FROM scan_jobs WHERE root_id = ?", (rid,)).fetchone()[0] == 1


def test_watcher_relays_scan_events(db, fsroot, settings):
    make_file(fsroot / "a.bin", 10)
    rid = add_root(db, fsroot)
    bus = RecordingBus()
    watcher = ScanEventWatcher(db, bus)  # type: ignore[arg-type]
    watcher._seed()
    queue = ScanManager(db, settings)
    worker = ScanWorker(db, settings, schedule=False)

    queue.request(rid)
    watcher.poll()
    assert bus.names() == ["scan_queued"]

    # Claimed, run and finished between two polls: still reported.
    worker._run(worker._claim())  # type: ignore[arg-type]
    watcher.poll()
    assert bus.names() == ["scan_queued", "scan_started", "scan_finished"]
    finished = bus.events[-1][1]
    assert finished["root_id"] == rid and finished["status"] == "complete" and finished["changes"] > 0

    # Progress of a running scan is relayed once per change.
    queue.request(rid)
    worker._claim()
    watcher.poll()
    with db.session() as conn:
        conn.execute("UPDATE scan_jobs SET progress_json = ? WHERE root_id = ?", (f'{{"root_id": {rid}, "files": 3}}', rid))
    watcher.poll()
    watcher.poll()
    assert bus.names().count("scan_progress") == 1

    # Cancelled while queued.
    with db.session() as conn:
        conn.execute("DELETE FROM scan_jobs")
    bus.events.clear()
    queue.request(rid)
    watcher.poll()
    queue.cancel(rid)
    watcher.poll()
    assert bus.names() == ["scan_queued", "scan_finished"] and bus.events[-1][1]["status"] == "cancelled"
