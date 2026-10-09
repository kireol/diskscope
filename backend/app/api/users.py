from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.auth import AuthError, User
from app.auth.local import create_user, delete_user, list_users, set_password
from app.schemas import PasswordChange, UserCreate
from app.services.container import AppState

from .deps import current_user, get_state

router = APIRouter(prefix="/auth")


def _require_local(state: AppState) -> None:
    if not state.auth.enabled:
        raise HTTPException(status_code=400, detail="Authentication is disabled (set DISKSCOPE_AUTH_ENABLED=true)")


@router.get("/me")
def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return {"username": user.username, "anonymous": user.anonymous}


@router.get("/users")
def users(state: AppState = Depends(get_state)) -> dict[str, Any]:
    _require_local(state)
    return {"items": list_users(state.db)}


@router.post("/users", status_code=201)
def add_user(body: UserCreate, state: AppState = Depends(get_state)) -> dict[str, Any]:
    _require_local(state)
    try:
        return {"id": create_user(state.db, body.username, body.password)}
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@router.put("/users/{user_id}/password")
def change_password(user_id: int, body: PasswordChange, state: AppState = Depends(get_state)) -> dict[str, Any]:
    _require_local(state)
    try:
        set_password(state.db, user_id, body.password)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    return {"ok": True}


@router.delete("/users/{user_id}")
def remove_user(user_id: int, state: AppState = Depends(get_state), user: User = Depends(current_user)) -> dict[str, Any]:
    _require_local(state)
    if user.id == user_id:
        raise HTTPException(status_code=409, detail="You cannot delete your own account")
    try:
        delete_user(state.db, user_id)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    return {"ok": True}
