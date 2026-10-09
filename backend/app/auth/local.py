"""Local username/password authentication with server-side sessions.

* Passwords are hashed with Argon2id (argon2-cffi defaults).
* Session tokens are 256-bit random values; only their SHA-256 hash is
  stored, so a leaked database does not yield usable sessions.
* The token travels in an HttpOnly, SameSite=Strict cookie.
* Failed logins are rate limited per client address and per username.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from starlette.requests import Request

from app.db.connection import Database, transaction

from .base import AuthError, User

log = logging.getLogger("app.auth")

COOKIE_NAME = "diskscope_session"
MAX_FAILURES = 5
FAILURE_WINDOW = 300.0
MIN_PASSWORD_LENGTH = 8

_hasher = PasswordHasher()
# Verified against when the username does not exist, so response timing does
# not reveal which usernames are valid.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RateLimiter:
    def __init__(self, max_failures: int = MAX_FAILURES, window: float = FAILURE_WINDOW):
        self.max = max_failures
        self.window = window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        items = [t for t in self._fails.get(key, []) if now - t < self.window]
        if items:
            self._fails[key] = items
        else:
            self._fails.pop(key, None)
        return items

    def blocked(self, *keys: str) -> float:
        """Seconds until retry is allowed (0 if not blocked)."""
        now = time.monotonic()
        with self._lock:
            waits = [self.window - (now - r[0]) for k in keys if len(r := self._recent(k, now)) >= self.max]
        return max(waits, default=0.0)

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                self._fails.setdefault(key, []).append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._fails.pop(key, None)


class LocalAuthProvider:
    name = "local"
    enabled = True
    supports_login = True

    def __init__(self, db: Database, session_ttl: int):
        self.db = db
        self.session_ttl = session_ttl
        self.limiter = RateLimiter()

    # ---------------------------------------------------------------- session

    def authenticate(self, request: Request) -> User | None:
        token = request.cookies.get(COOKIE_NAME)
        if not token or len(token) > 128:
            return None
        now = time.time()
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT u.id, u.username, s.expires_at FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
                (_token_hash(token),),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] < now:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
                return None
            return User(row["id"], row["username"])

    def login(self, username: str, password: str, client: str) -> tuple[User, str]:
        username = username.strip()
        keys = (f"ip:{client}", f"user:{username.lower()}")
        wait = self.limiter.blocked(*keys)
        if wait > 0:
            log.warning("login rate limited", extra={"username": username, "client": client})
            raise AuthError(f"Too many failed attempts; try again in {int(wait) + 1} seconds", status=429)
        with self.db.session() as conn:
            row = conn.execute("SELECT id, username, password_hash FROM users WHERE username = ?", (username,)).fetchone()
            ok = verify_password(row["password_hash"] if row else _DUMMY_HASH, password) and row is not None
            if not ok or row is None:
                self.limiter.fail(*keys)
                log.warning("login failed", extra={"username": username, "client": client})
                raise AuthError("Invalid username or password")
            self.limiter.reset(*keys)
            if _hasher.check_needs_rehash(row["password_hash"]):
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), row["id"]))
            token = secrets.token_urlsafe(32)
            now = time.time()
            with transaction(conn):
                conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (_token_hash(token), row["id"], now, now + self.session_ttl),
                )
                conn.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"]))
        log.info("login", extra={"username": row["username"], "client": client})
        return User(row["id"], row["username"]), token

    def logout(self, request: Request) -> None:
        token = request.cookies.get(COOKIE_NAME)
        if token:
            with self.db.session() as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


# ------------------------------------------------------------------ user admin


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters", status=422)
    if len(password) > 1024:
        raise AuthError("Password is too long", status=422)


def create_user(db: Database, username: str, password: str) -> int:
    username = username.strip()
    if not username or len(username) > 64 or any(c.isspace() for c in username):
        raise AuthError("Username must be 1-64 characters without spaces", status=422)
    validate_password(password)
    with db.session() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, hash_password(password), time.time()),
            )
        except sqlite3.IntegrityError as exc:
            raise AuthError("A user with that name already exists", status=409) from exc
    log.info("user created", extra={"username": username})
    return int(cur.lastrowid or 0)


def set_password(db: Database, user_id: int, password: str) -> None:
    validate_password(password)
    with db.session() as conn, transaction(conn):
        cur = conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
        if cur.rowcount == 0:
            raise AuthError("User not found", status=404)
        # Invalidate existing sessions on password change.
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    log.info("password changed", extra={"user_id": user_id})


def delete_user(db: Database, user_id: int) -> None:
    with db.session() as conn, transaction(conn):
        if conn.execute("SELECT count(*) FROM users").fetchone()[0] <= 1:
            raise AuthError("Cannot delete the last user", status=409)
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        if cur.rowcount == 0:
            raise AuthError("User not found", status=404)
    log.info("user deleted", extra={"user_id": user_id})


def list_users(db: Database) -> list[dict[str, object]]:
    with db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT id, username, created_at, last_login FROM users ORDER BY username")]


def ensure_admin(db: Database, username: str | None, password: str | None) -> None:
    """Create the bootstrap admin from the environment if no users exist."""
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
    if not username or not password:
        log.error(
            "authentication is enabled but no users exist; set DISKSCOPE_ADMIN_USERNAME and "
            "DISKSCOPE_ADMIN_PASSWORD or run 'python -m app.cli create-user'"
        )
        return
    create_user(db, username, password)
