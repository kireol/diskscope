"""Refresh a directory's cached listing just before it is shown.

Only the directory itself is re-listed (see ``Scanner.refresh_dir``); its
subdirectories are never descended into. Refreshes are skipped while a scan
of the root is active (the scan is already reconciling the tree) and are
throttled per directory, so paging, re-sorting and event-driven refetches
do not re-list the same directory over and over.
"""

from __future__ import annotations

import logging
import threading
import time

from app.db.connection import Database
from app.scanner import Scanner

from .events import EventBus
from .scan_manager import ScanManager
from .settings_service import SettingsService

log = logging.getLogger(__name__)

THROTTLE_SECONDS = 10.0
_MAX_TRACKED = 4096


class DirRefresher:
    def __init__(self, db: Database, scans: ScanManager, bus: EventBus, settings: SettingsService):
        self.db = db
        self.settings = settings
        self.scans = scans
        self.bus = bus
        self._lock = threading.Lock()
        self._recent: dict[int, float] = {}
        self._running: set[int] = set()

    def refresh(self, root_id: int, root_path: str, entry_id: int) -> int:
        """Refresh ``entry_id`` if due. Returns the number of changed rows."""
        if self.scans.is_active(root_id):
            return 0
        now = time.monotonic()
        with self._lock:
            if entry_id in self._running or now - self._recent.get(entry_id, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
                return 0
            self._running.add(entry_id)
            self._recent[entry_id] = now
            if len(self._recent) > _MAX_TRACKED:
                cutoff = now - THROTTLE_SECONDS
                self._recent = {k: v for k, v in self._recent.items() if v >= cutoff}
        try:
            exclude = self.settings.get().exclude_patterns
            changes = Scanner(self.db, root_id, root_path, threads=1, exclude=exclude).refresh_dir(entry_id)
        except Exception:  # a failed refresh must never break browsing; cached data is shown
            log.exception("directory refresh failed", extra={"root_id": root_id, "entry_id": entry_id})
            return 0
        finally:
            with self._lock:
                self._running.discard(entry_id)
        if changes:
            self.bus.publish("cache_changed", {"root_id": root_id, "dir_ids": [entry_id]})
        return changes
