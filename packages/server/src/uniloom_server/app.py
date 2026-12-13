# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""FastAPI application factory, lifespan binding, and unified error handling."""

from __future__ import annotations

import argparse
import ipaddress
import socket
import threading
import webbrowser
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from loguru import logger
from uniloom_core.context import AppContext
from uniloom_core.errors import ErrorCode, UniLoomError

from uniloom_server.api.v1 import router as v1_router

ERROR_STATUS_MAP: dict[ErrorCode, int] = {
    ErrorCode.WORKSPACE_NOT_FOUND: 404,
    ErrorCode.MOUNT_NOT_FOUND: 404,
    ErrorCode.SNAPSHOT_NOT_FOUND: 404,
    ErrorCode.PLUGIN_NOT_FOUND: 404,
    ErrorCode.CONTAINER_NOT_FOUND: 404,
    ErrorCode.OBJECT_NOT_FOUND: 404,
    ErrorCode.ASSET_NOT_FOUND: 404,
    ErrorCode.JOB_NOT_FOUND: 404,
    ErrorCode.WORKSPACE_INVALID_PATH: 400,
    ErrorCode.MOUNT_INVALID_PATH: 400,
    ErrorCode.EXPORT_INVALID_PATH: 400,
    ErrorCode.WORKSPACE_ALREADY_OPEN: 409,
    ErrorCode.MOUNT_DUPLICATE: 409,
    ErrorCode.JOB_CONFLICT: 409,
    ErrorCode.PREVIEW_UNSUPPORTED: 415,
    ErrorCode.INTERNAL_ERROR: 500,
}

_UVICORN_STARTUP_FAILURE_EXIT_CODE = 3


def create_app(
    *,
    discover_plugins: bool = True,
    frontend_dir: Path | None = None,
    mount_frontend: bool = True,
) -> FastAPI:
    """Creates and configures the UniLoom FastAPI application."""

    @asynccontextmanager
    async def _lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        async with AppContext.create(discover_plugins=discover_plugins) as ctx:
            app.state.app_context = ctx
            yield

    app = FastAPI(
        title="UniLoom API",
        version="1.0.0",
        description="Unified Unity AssetBundle management and inspection API",
        lifespan=_lifespan,
    )

    @app.exception_handler(UniLoomError)
    async def _uniloom_error_handler(_: Request, exc: UniLoomError) -> JSONResponse:
        status_code = ERROR_STATUS_MAP[exc.code]
        log = logger.error if status_code >= 500 else logger.warning
        log("API error [{}] {}: {}", status_code, exc.code.value, exc.message)
        return JSONResponse(status_code=status_code, content=exc.to_dict())

    @app.exception_handler(Exception)
    async def _unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.opt(exception=exc).error("Unhandled API exception")
        return JSONResponse(
            status_code=500,
            content={"code": ErrorCode.INTERNAL_ERROR.value, "message": "Internal server error", "details": {}},
        )

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Returns a lightweight liveness status response."""
        return {"status": "ok"}

    app.include_router(v1_router)

    if mount_frontend:
        resolved_file = Path(__file__).resolve()
        candidates = (
            [frontend_dir]
            if frontend_dir is not None
            else [
                *([resolved_file.parents[4] / "apps" / "web" / "dist"] if len(resolved_file.parents) > 4 else []),
                Path.cwd() / "apps" / "web" / "dist",
            ]
        )
        target_dir = next((p for p in candidates if (p / "index.html").is_file()), None)
        if target_dir is not None:
            app.frontend("/", directory=target_dir, fallback="index.html", check_dir=True)
            logger.info("Serving UniLoom Web UI from {}", target_dir)
        else:
            logger.info("Web UI build not found; running UniLoom server in API-only mode")

    return app


def _build_browser_url(host: str, port: int) -> str:
    if host == "0.0.0.0":
        target_host = "127.0.0.1"
    elif host == "::":
        target_host = "::1"
    else:
        target_host = host

    try:
        is_ipv6 = ipaddress.ip_address(target_host).version == 6
    except ValueError:
        is_ipv6 = False

    formatted_host = f"[{target_host}]" if is_ipv6 else target_host
    return f"http://{formatted_host}:{port}"


class _BrowserOpeningServer(uvicorn.Server):
    """Uvicorn server subclass that launches the browser in a daemon thread after binding."""

    def __init__(
        self,
        config: uvicorn.Config,
        *,
        opener: Callable[[str], object] = webbrowser.open,
    ) -> None:
        super().__init__(config)
        self._opener = opener

    def _open_browser_safe(self, url: str) -> None:
        try:
            self._opener(url)
        except Exception as exc:
            logger.warning("Failed to open browser for {}: {}", url, exc)

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if not self.started:
            return
        port = self.config.port
        if self.servers and self.servers[0].sockets:
            sockname = self.servers[0].sockets[0].getsockname()
            if isinstance(sockname, tuple) and len(sockname) >= 2 and isinstance(sockname[1], int):
                port = sockname[1]
        url = _build_browser_url(self.config.host, port)
        logger.info("Opening UniLoom Web UI in browser: {}", url)
        threading.Thread(target=self._open_browser_safe, args=(url,), daemon=True).start()


def run(argv: Sequence[str] | None = None) -> None:
    """Starts the local UniLoom API server bound to loopback by default."""
    parser = argparse.ArgumentParser(description="Start the local UniLoom API and Web UI server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=7999, help="Bind TCP port (default: 7999)")
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the UniLoom Web UI in the default browser after startup",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    config = uvicorn.Config(
        "uniloom_server.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_level="info",
    )
    server = _BrowserOpeningServer(config) if args.open else uvicorn.Server(config)
    with suppress(KeyboardInterrupt):
        server.run()
    if not server.started:
        raise SystemExit(_UVICORN_STARTUP_FAILURE_EXIT_CODE)
