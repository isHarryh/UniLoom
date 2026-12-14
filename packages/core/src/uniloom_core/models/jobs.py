# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Pydantic v2 models for protocol-agnostic asynchronous job tracking and events."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from uniloom_core.errors import ErrorCode


class JobStatus(StrEnum):
    """Lifecycle status of an asynchronous job."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobEventKind(StrEnum):
    """Structured event kinds emitted during job execution."""

    STARTED = "started"
    PROGRESS = "progress"
    WARNING = "warning"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StreamEventKind(StrEnum):
    """Event names emitted over the unified realtime SSE stream."""

    SNAPSHOT = "snapshot"
    HEARTBEAT = "heartbeat"
    JOB_UPDATE = "job_update"
    JOBS_CLEANED = "jobs_cleaned"


class JobInfo(BaseModel):
    """Current snapshot of a registered job's state."""

    id: str
    workspace_id: str | None = None
    title: str
    status: JobStatus
    message: str = ""
    done: float | None = None
    total: float | None = None
    progress_percent: float | None = None
    eta_seconds: float | None = None
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    error_code: ErrorCode | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class EventsSnapshotPayload(BaseModel):
    """Initial snapshot payload sent immediately when a realtime SSE client connects."""

    status: Literal["ok"] = "ok"
    jobs: list[JobInfo] = Field(default_factory=list)
    timestamp: datetime


class HeartbeatPayload(BaseModel):
    """Periodic liveness heartbeat payload sent over the realtime SSE stream."""

    status: Literal["ok"] = "ok"
    timestamp: datetime


class JobUpdatePayload(BaseModel):
    """Incremental job update payload broadcast over the realtime SSE stream."""

    event_kind: JobEventKind
    job: JobInfo
    warning: str | None = None
    timestamp: datetime


class JobsCleanedPayload(BaseModel):
    """Notification payload broadcast when finished jobs are cleaned up."""

    removed_ids: list[str] = Field(default_factory=list)
    timestamp: datetime


type GlobalStreamPayload = EventsSnapshotPayload | HeartbeatPayload | JobUpdatePayload | JobsCleanedPayload
