from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app import __version__
from app.auth import COOKIE_NAME, AuthError
from app.schemas import LoginRequest
from app.services.container import AppState

from .deps import client_address, get_state

router = APIRouter()


@router.get("/health")
def health(state: AppState = Depends(get_state)) -> dict[str, Any]:
    try:
        with state.db.session() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok", "version": __version__}


@router.get("/info")
def info(request: Request, state: AppState = Depends(get_state)) -> dict[str, Any]:
    """Public bootstrap information for the UI (no sensitive data)."""
    user = state.auth.authenticate(request)
    return {
        "name": "DiskScope",
        "version": __version__,
        "auth": {
            "enabled": state.auth.enabled,
            "provider": state.auth.name,
            "supports_login": state.auth.supports_login,
            "user": None if user is None else {"username": user.username, "anonymous": user.anonymous},
        },
    }


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, response: Response, state: AppState = Depends(get_state)) -> dict[str, Any]:
    try:
        user, token = state.auth.login(body.username, body.password, client_address(request))
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=state.config.session_ttl_seconds,
        httponly=True,
        secure=state.config.secure_cookies,
        samesite="strict",
        path="/",
    )
    return {"username": user.username}


@router.post("/auth/logout")
def logout(request: Request, response: Response, state: AppState = Depends(get_state)) -> dict[str, Any]:
    state.auth.logout(request)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict", secure=state.config.secure_cookies)
    return {"ok": True}
