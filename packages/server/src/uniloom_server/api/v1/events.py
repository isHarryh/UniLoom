# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Unified Server-Sent Events route for service heartbeat and background job updates."""

from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse, ServerSentEvent

from uniloom_server.deps import AppCtxDep

router = APIRouter(prefix="/events", tags=["events"])

SSE_HEARTBEAT_INTERVAL_SECONDS = 5.0


@router.get("", response_class=EventSourceResponse)
async def stream_events(ctx: AppCtxDep) -> AsyncIterator[ServerSentEvent]:
    """Streams initial job snapshots, live job updates, cleanup events, and periodic heartbeats."""
    stream = ctx.jobs.subscribe_all(heartbeat_interval=SSE_HEARTBEAT_INTERVAL_SECONDS)
    async with aclosing(stream):
        async for kind, payload in stream:
            yield ServerSentEvent(data=payload, event=kind.value)
