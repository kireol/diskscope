"""DiskScope application factory."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__
from app.api import browse, events, files, roots, scans, settings, system, users, widget
from app.api.deps import current_user
from app.auth.local import ensure_admin
from app.config import Config, load_config
from app.logging_setup import setup_logging
from app.services.container import AppState
from app.services.errors import ServiceError
from app.services.scan_worker import ScanWorker

log = logging.getLogger("app")

CSRF_HEADER = b"x-diskscope-request"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (
        b"content-security-policy",
        b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        b"connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
        b"form-action 'self'",
    ),
]


class SecurityMiddleware:
    """Adds security headers and enforces the anti-CSRF request header.

    Every state-changing API request must carry ``X-DiskScope-Request: 1``.
    Browsers only allow cross-origin requests to set custom headers after a
    CORS preflight, which DiskScope never grants, so other websites cannot
    forge requests (important when authentication is disabled on a LAN).
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        if path.startswith("/api/") and scope["method"] not in _SAFE_METHODS:
            headers = dict(scope["headers"])
            if headers.get(CSRF_HEADER) != b"1":
                body = json.dumps({"error": {"code": "csrf", "message": "Missing X-DiskScope-Request header"}}).encode()
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"application/json"), *SECURITY_HEADERS]})  # fmt: skip
                await send({"type": "http.response.body", "body": body})
                return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                extra = [(k, v) for k, v in SECURITY_HEADERS if k not in existing]
                if path.startswith("/api/") and b"cache-control" not in existing:
                    extra.append((b"cache-control", b"no-store"))
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _error(status: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    payload: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return JSONResponse(payload, status_code=status)


def create_app(config: Config | None = None, *, start_background: bool = True) -> FastAPI:
    config = config or load_config()
    if not logging.getLogger().handlers:
        # Started via `uvicorn app.main:create_app --factory` rather than the CLI.
        setup_logging(config.log_level, config.log_format)
    state = AppState.build(config)
    state.roots.bootstrap()
    if config.auth_enabled:
        ensure_admin(state.db, config.admin_username, config.admin_password)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state.bus.bind(asyncio.get_running_loop())
        worker: ScanWorker | None = None
        if start_background:
            state.scan_events.start()
            if config.scanner_mode == "embedded":
                worker = ScanWorker(state.db, state.settings, schedule=config.scan_on_startup,
                                    tick=config.scheduler_tick_seconds)  # fmt: skip
                state.scans.wake = worker.wake
                worker.start_thread()
        log.info("DiskScope started", extra={"version": __version__, "auth": config.auth_enabled,
                                             "data_dir": str(config.data_dir)})  # fmt: skip
        try:
            yield
        finally:
            if worker is not None:
                state.scans.wake = None
                await asyncio.to_thread(worker.stop)
            await asyncio.to_thread(state.scan_events.stop)
            state.jobs.shutdown()
            log.info("DiskScope stopped")

    app = FastAPI(
        title="DiskScope",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,  # Swagger UI loads assets from a CDN; the schema is at /api/openapi.json
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.ds = state

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {401: "unauthorized", 403: "forbidden", 404: "not_found", 409: "conflict", 429: "rate_limited"}
        return _error(exc.status_code, codes.get(exc.status_code, "error"), str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", ()) if p not in ("body", "query"))
        return _error(422, "invalid", f"{loc}: {first.get('msg', 'invalid input')}" if loc else "Invalid input")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled API error", extra={"path": request.url.path, "method": request.method})
        return _error(500, "internal", "Internal server error")

    public = APIRouter(prefix="/api/v1")
    public.include_router(system.router)
    public.include_router(widget.router)
    protected = APIRouter(prefix="/api/v1", dependencies=[Depends(current_user)])
    for module in (users, roots, browse, scans, settings, files, events):
        protected.include_router(module.router)
    app.include_router(public)
    app.include_router(protected)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def _api_404(rest: str) -> Response:
        return _error(404, "not_found", "Unknown API endpoint")

    _mount_frontend(app, config.static_dir)
    app.add_middleware(SecurityMiddleware)
    if config.allowed_hosts != ["*"]:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.allowed_hosts)
    return app


def _mount_frontend(app: FastAPI, static_dir: Path | None) -> None:
    if static_dir is None or not (static_dir / "index.html").is_file():

        @app.get("/", include_in_schema=False)
        async def _no_ui() -> Response:
            return JSONResponse({"name": "DiskScope", "message": "Frontend not built; API is at /api/v1"})

        return
    index = static_dir / "index.html"
    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def _spa(path: str) -> Response:
        candidate = (static_dir / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static_dir.resolve()):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
