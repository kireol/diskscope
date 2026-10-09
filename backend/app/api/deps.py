from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import Depends, HTTPException, Request

from app.auth import User
from app.services.container import AppState


def get_state(request: Request) -> AppState:
    return request.app.state.ds  # type: ignore[no-any-return]


def get_conn(state: AppState = Depends(get_state)) -> Iterator[sqlite3.Connection]:
    conn = state.db.connect()
    try:
        yield conn
    finally:
        conn.close()


def current_user(request: Request, state: AppState = Depends(get_state)) -> User:
    user = state.auth.authenticate(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    request.state.user = user
    return user


def actor(user: User, request: Request) -> str:
    client = request.client.host if request.client else "?"
    return f"{user.username}@{client}"


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"
