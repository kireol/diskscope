"""Authentication abstraction.

An :class:`AuthProvider` turns an incoming request into a :class:`User` (or
``None``). The API only depends on this interface, so further providers
(trusted reverse-proxy header, OIDC, LDAP, ...) can be added without
touching the endpoints: implement ``authenticate`` (and ``login``/``logout``
if the provider manages its own sessions) and select it in
``app.auth.build_provider``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from starlette.requests import Request


@dataclass(frozen=True)
class User:
    id: int | None
    username: str
    anonymous: bool = False


ANONYMOUS = User(id=None, username="anonymous", anonymous=True)


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.message = message
        self.status = status


class AuthProvider(Protocol):
    name: str
    enabled: bool
    supports_login: bool

    def authenticate(self, request: Request) -> User | None: ...

    def login(self, username: str, password: str, client: str) -> tuple[User, str]: ...

    def logout(self, request: Request) -> None: ...


class NoAuthProvider:
    """Authentication disabled: every request acts as the anonymous user."""

    name = "none"
    enabled = False
    supports_login = False

    def authenticate(self, request: Request) -> User | None:
        return ANONYMOUS

    def login(self, username: str, password: str, client: str) -> tuple[User, str]:
        raise AuthError("Authentication is disabled", status=400)

    def logout(self, request: Request) -> None:
        return None
