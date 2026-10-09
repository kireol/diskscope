from app.config import Config
from app.db.connection import Database

from .base import ANONYMOUS, AuthError, AuthProvider, NoAuthProvider, User
from .local import COOKIE_NAME, LocalAuthProvider


def build_provider(config: Config, db: Database) -> AuthProvider:
    if config.auth_enabled:
        return LocalAuthProvider(db, config.session_ttl_seconds)
    return NoAuthProvider()


__all__ = ["ANONYMOUS", "COOKIE_NAME", "AuthError", "AuthProvider", "User", "build_provider"]
