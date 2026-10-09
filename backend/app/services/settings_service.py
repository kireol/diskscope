"""Runtime settings stored in the ``settings`` table (JSON values)."""

from __future__ import annotations

import json
import threading
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import Config
from app.db.connection import Database, transaction


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_scan_enabled: bool = True
    scan_interval_seconds: int = Field(3600, ge=60, le=30 * 86400)
    scan_threads: int = Field(4, ge=1, le=32)
    exclude_patterns: list[str] = Field(default_factory=list, max_length=200)
    case_sensitive_search: bool = False
    ui_mode: Literal["ncdu", "modern"] = "ncdu"
    page_size: Literal[100, 250, 500, 1000] = 250
    dirs_first: bool = False
    downloads_enabled: bool = True

    @field_validator("exclude_patterns")
    @classmethod
    def _patterns(cls, value: list[str]) -> list[str]:
        cleaned = []
        for pattern in value:
            pattern = pattern.strip()
            if not pattern:
                continue
            if len(pattern) > 256 or "\x00" in pattern:
                raise ValueError("invalid exclude pattern")
            cleaned.append(pattern)
        return cleaned


class SettingsService:
    def __init__(self, db: Database, config: Config):
        self.db = db
        self.config = config
        self._lock = threading.Lock()
        self._cache: AppSettings | None = None

    def _defaults(self) -> AppSettings:
        return AppSettings(auto_scan_enabled=self.config.auto_scan, scan_interval_seconds=self.config.scan_interval)

    def get(self) -> AppSettings:
        with self._lock:
            if self._cache is None:
                self._cache = self._load()
            return self._cache

    def invalidate(self) -> None:
        """Forget the cached settings so the next get() re-reads them (another process may have changed them)."""
        with self._lock:
            self._cache = None

    def _load(self) -> AppSettings:
        data = self._defaults().model_dump()
        with self.db.session() as conn:
            for row in conn.execute("SELECT key, value FROM settings"):
                if row["key"] in data:
                    data[row["key"]] = json.loads(row["value"])
        try:
            return AppSettings(**data)
        except ValueError:
            return self._defaults()

    def update(self, patch: dict[str, Any]) -> AppSettings:
        with self._lock:
            current = self._cache or self._load()
            merged = AppSettings(**{**current.model_dump(), **patch})
            with self.db.session() as conn, transaction(conn):
                for key, value in merged.model_dump().items():
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, json.dumps(value)),
                    )
            self._cache = merged
            return merged
