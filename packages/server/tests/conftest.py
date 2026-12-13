# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Shared fixtures and SSE helpers for `uniloom-server` API tests."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from uniloom_server.app import create_app


def parse_sse_events(raw_lines: list[str]) -> list[tuple[str, dict[str, Any]]]:
    """Parses Server-Sent Events `event:` / `data:` pairs into structured tuples."""
    parsed: list[tuple[str, dict[str, Any]]] = []
    current_event: str | None = None
    for line in raw_lines:
        if line.startswith("event: "):
            current_event = line.removeprefix("event: ").strip()
        elif line.startswith("data: ") and current_event is not None:
            parsed.append((current_event, json.loads(line.removeprefix("data: "))))
            current_event = None
    return parsed


async def collect_job_sse(client: AsyncClient, job_id: str) -> list[tuple[str, dict[str, Any]]]:
    """Streams a job's SSE endpoint until completion and returns all parsed events."""
    lines: list[str] = []
    async with client.stream("GET", f"/api/v1/jobs/{job_id}/events") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        async for line in resp.aiter_lines():
            if line:
                lines.append(line)
    return parse_sse_events(lines)


@pytest_asyncio.fixture
async def server_app() -> AsyncIterator[FastAPI]:
    """Provides a FastAPI app instance with its lifespan cleanly initialized."""
    app = create_app(discover_plugins=False, mount_frontend=False)
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture
async def async_client(server_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Provides an ASGI test client bound to the initialized FastAPI app."""
    async with AsyncClient(transport=ASGITransport(app=server_app), base_url="http://test") as client:
        yield client


@pytest.fixture
def unity_base_bundles(pytestconfig: pytest.Config) -> Path:
    """Returns the verified path to the repository's Unity 2022.3 base test bundles."""
    path = pytestconfig.rootpath / "tests" / "bundles" / "unity_2022" / "base"
    assert path.is_dir(), f"Missing Unity base test bundles at {path}"
    return path
