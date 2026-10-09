"""Deployment configuration loaded from environment variables.

Runtime-tunable options (scan interval, UI mode, ...) live in the database
(see services/settings_service.py). Values here are process-level settings
that are fixed for the lifetime of the process, plus defaults used to seed
the database on first start.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(value: str | None, default: int) -> int:
    if value is None or value.strip() == "":
        return default
    return int(value)


def _list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Config:
    data_dir: Path
    log_level: str = "INFO"
    log_format: str = "json"
    host: str = "0.0.0.0"
    port: int = 8080
    auth_enabled: bool = False
    admin_username: str | None = None
    admin_password: str | None = None
    session_ttl_seconds: int = 7 * 24 * 3600
    secure_cookies: bool = False
    scan_interval: int = 3600
    auto_scan: bool = True
    # "Name=/path;Name2=/path2" used to seed roots on first start.
    roots_spec: str | None = None
    # Directory whose subdirectories are auto-added as roots on first start.
    roots_dir: str | None = "/roots"
    # If non-empty, every root path must live under one of these prefixes.
    allowed_root_prefixes: list[str] = field(default_factory=list)
    allowed_hosts: list[str] = field(default_factory=lambda: ["*"])
    static_dir: Path | None = None
    scan_on_startup: bool = True
    scheduler_tick_seconds: int = 30
    # "embedded": the web process also runs scans (on a thread).
    # "external": scans run in a separate `python -m app.cli scanner` process.
    scanner_mode: str = "embedded"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "diskscope.db"


def load_config(env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    g = env.get
    data_dir = Path(g("DISKSCOPE_DATA_DIR", "./data")).expanduser()
    static = g("DISKSCOPE_STATIC_DIR")
    if static:
        static_dir: Path | None = Path(static)
    else:
        candidate = Path(__file__).resolve().parent / "static"
        static_dir = candidate if candidate.is_dir() else None
    interval = _int(g("DISKSCOPE_SCAN_INTERVAL"), 3600)
    if interval < 60:
        raise ValueError("DISKSCOPE_SCAN_INTERVAL must be at least 60 seconds")
    scanner_mode = g("DISKSCOPE_SCANNER_MODE", "embedded").strip().lower() or "embedded"
    if scanner_mode not in ("embedded", "external"):
        raise ValueError("DISKSCOPE_SCANNER_MODE must be 'embedded' or 'external'")
    return Config(
        data_dir=data_dir,
        log_level=g("DISKSCOPE_LOG_LEVEL", "INFO").upper(),
        log_format=g("DISKSCOPE_LOG_FORMAT", "json").lower(),
        host=g("DISKSCOPE_HOST", "0.0.0.0"),
        port=_int(g("DISKSCOPE_PORT"), 8080),
        auth_enabled=_bool(g("DISKSCOPE_AUTH_ENABLED"), False),
        admin_username=g("DISKSCOPE_ADMIN_USERNAME") or None,
        admin_password=g("DISKSCOPE_ADMIN_PASSWORD") or None,
        session_ttl_seconds=_int(g("DISKSCOPE_SESSION_TTL"), 7 * 24 * 3600),
        secure_cookies=_bool(g("DISKSCOPE_SECURE_COOKIES"), False),
        scan_interval=interval,
        auto_scan=_bool(g("DISKSCOPE_AUTO_SCAN"), True),
        roots_spec=g("DISKSCOPE_ROOTS") or None,
        roots_dir=g("DISKSCOPE_ROOTS_DIR", "/roots") or None,
        allowed_root_prefixes=[os.path.normpath(p) for p in _list(g("DISKSCOPE_ALLOWED_ROOT_PREFIXES"))],
        allowed_hosts=_list(g("DISKSCOPE_ALLOWED_HOSTS")) or ["*"],
        static_dir=static_dir,
        scan_on_startup=_bool(g("DISKSCOPE_SCAN_ON_STARTUP"), True),
        scanner_mode=scanner_mode,
    )
