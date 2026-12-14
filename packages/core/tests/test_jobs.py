# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for JobManager mutual exclusion, ETA, warning isolation, global stream, failure, and cancellation."""

import asyncio
from typing import Any

import pytest
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models import (
    EventsSnapshotPayload,
    JobEventKind,
    JobsCleanedPayload,
    JobStatus,
    JobUpdatePayload,
    StreamEventKind,
)
from uniloom_core.pipeline.jobs import JobContext, JobManager


async def test_job_conflict_warning_isolation_and_global_stream() -> None:
    manager = JobManager()
    progress_ready = asyncio.Event()
    gate = asyncio.Event()

    async def slow_runner(ctx: JobContext) -> dict[str, Any]:
        ctx.update_progress(0, 2, message="Step 0")
        await asyncio.sleep(0.01)
        ctx.update_progress(1, 2, message="Step 1")
        ctx.warn("Minor warning")
        progress_ready.set()
        await gate.wait()
        ctx.update_progress(2, 2, message="All done")
        return {"ok": True}

    collected_stream: list[tuple[StreamEventKind, Any]] = []
    snapshot_ready = asyncio.Event()

    async def consume() -> None:
        async for kind, payload in manager.subscribe_all(heartbeat_interval=10.0):
            collected_stream.append((kind, payload))
            if kind == StreamEventKind.SNAPSHOT:
                snapshot_ready.set()
            elif kind == StreamEventKind.JOBS_CLEANED:
                break

    consumer_task = asyncio.create_task(consume())
    await asyncio.wait_for(snapshot_ready.wait(), timeout=2.0)

    job = await manager.submit(
        title="Slow scan",
        runner=slow_runner,
        exclusive_keys={"ws:1:scan"},
        workspace_id="ws_1",
    )
    assert job.workspace_id == "ws_1"

    with pytest.raises(UniLoomError) as exc_info:
        await manager.submit(title="Duplicate", runner=slow_runner, exclusive_keys={"ws:1:scan"})
    assert exc_info.value.code == ErrorCode.JOB_CONFLICT

    await asyncio.wait_for(progress_ready.wait(), timeout=2.0)

    running = manager.get_job(job.id)
    assert running.status == JobStatus.RUNNING
    assert running.workspace_id == "ws_1"
    assert running.message == "Step 1"
    assert running.warnings == ["Minor warning"]
    assert running.eta_seconds is not None
    assert running.eta_seconds > 0
    assert manager.cleanup_completed() == 0

    gate.set()
    final_info = await manager.wait_for_job(job.id)

    assert final_info.status == JobStatus.COMPLETED
    assert final_info.message == "All done"
    assert final_info.warnings == ["Minor warning"]
    assert final_info.eta_seconds is None
    assert final_info.result == {"ok": True}

    assert manager.cleanup_completed() == 1
    await asyncio.wait_for(consumer_task, timeout=2.0)

    assert collected_stream[0][0] == StreamEventKind.SNAPSHOT
    assert isinstance(collected_stream[0][1], EventsSnapshotPayload)
    assert collected_stream[0][1].jobs == []

    job_updates = [payload for kind, payload in collected_stream if kind == StreamEventKind.JOB_UPDATE]
    assert all(isinstance(item, JobUpdatePayload) for item in job_updates)
    update_kinds = {item.event_kind for item in job_updates}
    assert {
        JobEventKind.STARTED,
        JobEventKind.PROGRESS,
        JobEventKind.WARNING,
        JobEventKind.COMPLETED,
    }.issubset(update_kinds)
    assert all(item.job.workspace_id == "ws_1" for item in job_updates)
    warning_updates = [item for item in job_updates if item.event_kind == JobEventKind.WARNING]
    assert warning_updates[0].warning == "Minor warning"

    cleaned_kind, cleaned_payload = collected_stream[-1]
    assert cleaned_kind == StreamEventKind.JOBS_CLEANED
    assert isinstance(cleaned_payload, JobsCleanedPayload)
    assert cleaned_payload.removed_ids == [job.id]


async def test_global_stream_heartbeat_and_shutdown() -> None:
    manager = JobManager()
    seen: list[StreamEventKind] = []

    async def consume() -> None:
        async for kind, _ in manager.subscribe_all(heartbeat_interval=0.02):
            seen.append(kind)
            if kind == StreamEventKind.HEARTBEAT:
                break

    await asyncio.wait_for(consume(), timeout=2.0)
    assert seen == [StreamEventKind.SNAPSHOT, StreamEventKind.HEARTBEAT]

    await manager.shutdown()
    post_shutdown = [kind async for kind, _ in manager.subscribe_all(heartbeat_interval=0.02)]
    assert post_shutdown == [StreamEventKind.SNAPSHOT]

    async def noop(_: JobContext) -> dict[str, Any]:
        return {}

    with pytest.raises(UniLoomError) as exc_info:
        await manager.submit(title="Late job", runner=noop)
    assert exc_info.value.code == ErrorCode.JOB_CONFLICT


async def test_failed_and_cancelled_jobs() -> None:
    manager = JobManager()

    async def failing(ctx: JobContext) -> dict[str, Any]:
        ctx.update_progress(0, 2)
        await asyncio.sleep(0.01)
        ctx.update_progress(1, 2)
        raise UniLoomError(ErrorCode.MOUNT_INVALID_PATH, "Mount vanished")

    f_job = await manager.submit(title="Fail", runner=failing, workspace_id="ws_fail")
    f_info = await manager.wait_for_job(f_job.id)
    assert f_info.status == JobStatus.FAILED
    assert f_info.workspace_id == "ws_fail"
    assert f_info.error_code == ErrorCode.MOUNT_INVALID_PATH
    assert f_info.eta_seconds is None

    started = asyncio.Event()

    async def forever(_: JobContext) -> dict[str, Any]:
        started.set()
        await asyncio.sleep(60)
        return {}

    c_job = await manager.submit(title="Forever", runner=forever, exclusive_keys={"ws:cancel"})
    await asyncio.wait_for(started.wait(), timeout=2.0)

    cancelled_seen: list[JobEventKind] = []
    ready = asyncio.Event()

    async def watch_shutdown() -> None:
        async for kind, payload in manager.subscribe_all(heartbeat_interval=10.0):
            if kind == StreamEventKind.SNAPSHOT:
                ready.set()
            elif (
                kind == StreamEventKind.JOB_UPDATE
                and isinstance(payload, JobUpdatePayload)
                and payload.job.id == c_job.id
            ):
                cancelled_seen.append(payload.event_kind)

    watcher = asyncio.create_task(watch_shutdown())
    await asyncio.wait_for(ready.wait(), timeout=2.0)

    await manager.shutdown()
    await asyncio.wait_for(watcher, timeout=2.0)

    c_info = await manager.wait_for_job(c_job.id)
    assert c_info.status == JobStatus.CANCELLED
    assert cancelled_seen[-1] == JobEventKind.CANCELLED
    assert manager.cleanup_completed() == 2
