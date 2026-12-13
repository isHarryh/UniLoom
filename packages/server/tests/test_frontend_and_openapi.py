# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for offline OpenAPI export, static SPA hosting via `app.frontend()`, and browser URL helpers."""

import json
from pathlib import Path

import pytest
import uvicorn
from httpx import ASGITransport, AsyncClient
from uniloom_server.app import _BrowserOpeningServer, _build_browser_url, create_app
from uniloom_server.openapi import main as openapi_main


def test_offline_openapi_export_writes_core_routes(tmp_path: Path) -> None:
    out_file = tmp_path / "openapi.json"
    assert openapi_main(["--output", str(out_file)]) == 0
    schema = json.loads(out_file.read_text(encoding="utf-8"))
    assert "/health" in schema["paths"]
    assert "/api/v1/workspaces" in schema["paths"]
    assert "/api/v1/workspaces/open" in schema["paths"]


@pytest.mark.parametrize(
    ("host", "port", "expected"),
    [
        ("127.0.0.1", 7999, "http://127.0.0.1:7999"),
        ("0.0.0.0", 8080, "http://127.0.0.1:8080"),
        ("::", 7999, "http://[::1]:7999"),
        ("::1", 7999, "http://[::1]:7999"),
        ("localhost", 9000, "http://localhost:9000"),
    ],
)
def test_build_browser_url_handles_ipv4_ipv6_and_wildcards(host: str, port: int, expected: str) -> None:
    assert _build_browser_url(host, port) == expected


def test_browser_opening_server_isolates_opener_errors() -> None:
    def _failing_opener(_url: str) -> None:
        raise OSError("no display available")

    config = uvicorn.Config("uniloom_server.app:create_app", factory=True)
    server = _BrowserOpeningServer(config, opener=_failing_opener)
    server._open_browser_safe("http://127.0.0.1:7999")


async def test_frontend_static_hosting_and_spa_fallback(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>UniLoom SPA</body></html>", encoding="utf-8")
    (assets_dir / "bundle.js").write_text("console.log('uniloom');", encoding="utf-8")

    app = create_app(discover_plugins=False, frontend_dir=dist_dir)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        workspaces = await client.get("/api/v1/workspaces")
        assert workspaces.status_code == 200
        assert workspaces.json() == []

        missing_api = await client.get("/api/v1/does-not-exist", headers={"Accept": "application/json"})
        assert missing_api.status_code == 404

        root_html = await client.get("/", headers={"Accept": "text/html"})
        assert root_html.status_code == 200
        assert "UniLoom SPA" in root_html.text

        asset_js = await client.get("/assets/bundle.js")
        assert asset_js.status_code == 200
        assert "uniloom" in asset_js.text

        spa_route = await client.get("/workspaces/demo-id", headers={"Accept": "text/html,application/xhtml+xml"})
        assert spa_route.status_code == 200
        assert "UniLoom SPA" in spa_route.text


async def test_missing_frontend_dir_falls_back_to_api_only_mode(tmp_path: Path) -> None:
    missing_dir = tmp_path / "missing_dist"
    app = create_app(discover_plugins=False, frontend_dir=missing_dir)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        root = await client.get("/", headers={"Accept": "text/html"})
        assert root.status_code == 404
