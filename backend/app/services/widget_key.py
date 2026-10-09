"""API key for the read-only dashboard widget endpoint (``GET /api/v1/widget``).

The key grants access to that one endpoint and nothing else, so a dashboard
such as Homepage can show summary numbers without a login session. Only the
SHA-256 hash is stored (in the ``settings`` table); the key itself is shown
once, when it is generated with ``python -m app.cli widget-key``.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.db.connection import Database

SETTING_KEY = "widget_api_key_sha256"


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate(db: Database) -> str:
    """Create a new key, replacing any previous one, and return it."""
    key = "dsw_" + secrets.token_urlsafe(32)
    with db.session() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (SETTING_KEY, _hash(key)),
        )
    return key


def revoke(db: Database) -> bool:
    with db.session() as conn:
        return conn.execute("DELETE FROM settings WHERE key = ?", (SETTING_KEY,)).rowcount > 0


def verify(db: Database, key: str | None) -> bool:
    if not key or len(key) > 256:
        return False
    with db.session() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    return row is not None and hmac.compare_digest(row["value"], _hash(key))
