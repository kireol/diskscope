"""Wiring of long-lived services (one instance per application)."""

from __future__ import annotations

from dataclasses import dataclass

from app.auth import AuthProvider, build_provider
from app.config import Config
from app.db.connection import Database
from app.filesystem.ops import FileOps

from .dir_refresh import DirRefresher
from .events import EventBus
from .jobs import JobManager
from .roots_service import RootsService
from .scan_manager import ScanEventWatcher, ScanManager
from .settings_service import SettingsService


@dataclass
class AppState:
    config: Config
    db: Database
    bus: EventBus
    settings: SettingsService
    roots: RootsService
    scans: ScanManager
    scan_events: ScanEventWatcher
    jobs: JobManager
    ops: FileOps
    auth: AuthProvider
    refresher: DirRefresher

    @classmethod
    def build(cls, config: Config) -> AppState:
        db = Database(config.db_path)
        db.init()
        bus = EventBus()
        settings = SettingsService(db, config)
        roots = RootsService(db, config)
        scans = ScanManager(db, settings)
        scan_events = ScanEventWatcher(db, bus)
        jobs = JobManager(bus)
        ops = FileOps(db, roots, jobs, bus)
        refresher = DirRefresher(db, scans, bus, settings)
        return cls(config, db, bus, settings, roots, scans, scan_events, jobs, ops, build_provider(config, db), refresher)
