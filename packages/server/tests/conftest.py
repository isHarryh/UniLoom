# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Shared fixtures and live ASGI SSE helpers for `uniloom-server` API tests."""

import asyncio
import json
from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from uniloom_server.app import create_app

_TERMINAL_JOB_STATUSES = frozenset({"completed", "failed", "cancelled"})
_JOB_WAIT_TIMEOUT_SECONDS = 10.0


@asynccontextmanager
async def open_sse_stream(
    app: FastAPI,
    path: str = "/api/v1/events",
) -> AsyncIterator[AsyncIterator[tuple[str, dict[str, Any]]]]:
    """Opens a live ASGI SSE stream against `app` and sends `http.disconnect` on exit."""
    chunk_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    disconnected = asyncio.Event()
    started = asyncio.Event()
    status_holder: dict[str, Any] = {}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [(b"accept", b"text/event-stream")],
        "client": ("127.0.0.1", 0),
        "server": ("test", 80),
        "root_path": "",
    }

    async def receive() -> dict[str, Any]:
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status_holder["status"] = message["status"]
            status_holder["headers"] = {k.lower(): v for k, v in message.get("headers", [])}
            started.set()
        elif message["type"] == "http.response.body":
            body = message.get("body", b"")
            if body:
                await chunk_queue.put(body)
            if not message.get("more_body", False):
                await chunk_queue.put(None)

    async def _run_app() -> None:
        try:
            await app(scope, receive, send)
        finally:
            started.set()
            await chunk_queue.put(None)

    task = asyncio.create_task(_run_app())
    try:
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert status_holder.get("status") == 200
        assert status_holder["headers"][b"content-type"].startswith(b"text/event-stream")

        async def _events() -> AsyncIterator[tuple[str, dict[str, Any]]]:
            buffer = ""
            current_event: str | None = None
            while True:
                chunk = await chunk_queue.get()
                if chunk is None:
                    break
                buffer += chunk.decode("utf-8")
                while "\n" in buffer:
                    raw_line, buffer = buffer.split("\n", 1)
                    line = raw_line.rstrip("\r")
                    if line.startswith("event: "):
                        current_event = line.removeprefix("event: ").strip()
                    elif line.startswith("data: ") and current_event is not None:
                        yield (current_event, json.loads(line.removeprefix("data: ")))
                        current_event = None

        yield _events()
    finally:
        disconnected.set()
        try:
            await asyncio.wait_for(task, timeout=2.0)
        except TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def wait_for_job_via_events(app: FastAPI, job_id: str) -> dict[str, Any]:
    """Subscribes to `GET /api/v1/events` until `job_id` reaches a terminal state and returns its `JobInfo`."""
    async with asyncio.timeout(_JOB_WAIT_TIMEOUT_SECONDS), open_sse_stream(app) as events:
        async for event_name, payload in events:
            if event_name == "snapshot":
                for job in payload.get("jobs", []):
                    if job["id"] == job_id and job["status"] in _TERMINAL_JOB_STATUSES:
                        return job
            elif event_name == "job_update":
                job = payload["job"]
                if job["id"] == job_id and job["status"] in _TERMINAL_JOB_STATUSES:
                    return job
    raise AssertionError(f"SSE stream closed before job '{job_id}' reached a terminal state")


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
