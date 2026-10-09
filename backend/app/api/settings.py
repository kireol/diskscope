from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import ValidationError

from app.services.container import AppState
from app.services.errors import Invalid

from .deps import get_state

router = APIRouter(prefix="/settings")


def _out(state: AppState) -> dict[str, Any]:
    cfg = state.config
    return {
        **state.settings.get().model_dump(),
        # Deployment-level (environment) settings, read-only in the UI.
        "deployment": {
            "auth_enabled": cfg.auth_enabled,
            "allowed_root_prefixes": cfg.allowed_root_prefixes,
            "data_dir": str(cfg.data_dir),
        },
    }


@router.get("")
def get_settings(state: AppState = Depends(get_state)) -> dict[str, Any]:
    return _out(state)


@router.put("")
def put_settings(patch: dict[str, Any] = Body(...), state: AppState = Depends(get_state)) -> dict[str, Any]:
    patch.pop("deployment", None)
    try:
        state.settings.update(patch)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(p) for p in first.get("loc", ()))
        raise Invalid(f"{field}: {first.get('msg')}" if field else str(first.get("msg"))) from exc
    state.bus.publish("settings_changed", {})
    return _out(state)
