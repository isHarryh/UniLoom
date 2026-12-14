# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Protocol-agnostic asynchronous job manager with progress tracking and unified event streaming."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.jobs import (
    EventsSnapshotPayload,
    GlobalStreamPayload,
    HeartbeatPayload,
    JobEventKind,
    JobInfo,
    JobsCleanedPayload,
    JobStatus,
    JobUpdatePayload,
    StreamEventKind,
)

type JobRunner = Callable[[JobContext], Awaitable[dict[str, Any] | None]]
type StreamMessage = tuple[StreamEventKind, GlobalStreamPayload]

_MAX_PROGRESS_SAMPLES = 10
_MAX_WARNINGS = 200
_TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})


class _ManagedJob:
    def __init__(
        self,
        job_id: str,
        title: str,
        exclusive_keys: set[str],
        broadcast: Callable[[StreamEventKind, GlobalStreamPayload], None],
        *,
        workspace_id: str | None = None,
    ) -> None:
        self.id = job_id
        self.workspace_id = workspace_id
        self.title = title
        self.exclusive_keys = set(exclusive_keys)
        self.status = JobStatus.PENDING
        self.message = ""
        self.done: float | None = None
        self.total: float | None = None
        self.warnings: list[str] = []
        self.error: str | None = None
        self.error_code: ErrorCode | None = None
        self.result: dict[str, Any] = {}
        self.created_at = datetime.now(UTC)
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None

        self._samples: deque[tuple[float, float]] = deque(maxlen=_MAX_PROGRESS_SAMPLES)
        self._broadcast = broadcast
        self._task: asyncio.Task[None] | None = None

    @property
    def is_finished(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    @property
    def progress_percent(self) -> float | None:
        if self.done is None or self.total is None:
            return None
        if self.total <= 0:
            return 0.0
        return max(0.0, min(1.0, self.done / self.total))

    def compute_eta(self) -> float | None:
        if self.status != JobStatus.RUNNING or len(self._samples) < 2:
            return None
        current = self.progress_percent
        if current is None or current >= 1.0:
            return None

        oldest_t, oldest_p = self._samples[0]
        newest_t, newest_p = self._samples[-1]
        elapsed = newest_t - oldest_t
        delta = newest_p - oldest_p
        if elapsed <= 0 or delta <= 0:
            return None

        eta = (1.0 - current) / (delta / elapsed)
        return eta if eta > 0 else None

    def record_progress(self, done: float, total: float) -> None:
        if self.is_finished:
            return
        self.done = done
        self.total = total
        percent = self.progress_percent
        if percent is not None:
            self._samples.append((time.monotonic(), percent))

    def _emit(self, kind: JobEventKind, *, warning: str | None = None) -> None:
        self._broadcast(
            StreamEventKind.JOB_UPDATE,
            JobUpdatePayload(
                event_kind=kind,
                job=self.to_info(),
                warning=warning,
                timestamp=datetime.now(UTC),
            ),
        )

    def emit_progress(self, kind: JobEventKind, *, message: str | None = None) -> None:
        if self.is_finished:
            return
        warning_text: str | None = None
        if kind == JobEventKind.WARNING:
            if message:
                warning_text = message
                if len(self.warnings) < _MAX_WARNINGS:
                    self.warnings.append(message)
        elif message is not None:
            self.message = message
        self._emit(kind, warning=warning_text)

    def finish(
        self,
        status: JobStatus,
        kind: JobEventKind,
        *,
        message: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        error_code: ErrorCode | None = None,
    ) -> None:
        self.status = status
        self.finished_at = datetime.now(UTC)
        self.message = message
        if result is not None:
            self.result = result
        self.error = error
        self.error_code = error_code
        self._emit(kind)

    def to_info(self) -> JobInfo:
        return JobInfo(
            id=self.id,
            workspace_id=self.workspace_id,
            title=self.title,
            status=self.status,
            message=self.message,
            done=self.done,
            total=self.total,
            progress_percent=self.progress_percent,
            eta_seconds=self.compute_eta(),
            warnings=list(self.warnings),
            error=self.error,
            error_code=self.error_code,
            result=dict(self.result),
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
        )


class JobContext:
    """Controlled progress reporting handle passed into job runner coroutines."""

    def __init__(self, job: _ManagedJob) -> None:
        self._job = job

    @property
    def job_id(self) -> str:
        """Returns the current job identifier."""
        return self._job.id

    def update_progress(self, done: float, total: float, *, message: str | None = None) -> None:
        """Updates job progress counters and broadcasts a `progress` event."""
        self._job.record_progress(done, total)
        self._job.emit_progress(JobEventKind.PROGRESS, message=message)

    def update_message(self, message: str) -> None:
        """Updates the status message and broadcasts a `progress` event."""
        self._job.emit_progress(JobEventKind.PROGRESS, message=message)

    def warn(self, message: str) -> None:
        """Emits a non-fatal `warning` event without overwriting the job status message."""
        logger.warning("Job '{}': {}", self._job.id, message)
        self._job.emit_progress(JobEventKind.WARNING, message=message)


class JobManager:
    """Coordinates background jobs with mutual exclusion and unified global event streaming."""

    def __init__(self) -> None:
        self._jobs: dict[str, _ManagedJob] = {}
        self._global_subscribers: set[asyncio.Queue[StreamMessage | None]] = set()
        self._counter = 0
        self._is_shut_down = False

    def _require_job(self, job_id: str) -> _ManagedJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise UniLoomError(ErrorCode.JOB_NOT_FOUND, f"Job not found: {job_id}", details={"job_id": job_id})
        return job

    def _broadcast(self, kind: StreamEventKind, payload: GlobalStreamPayload) -> None:
        message: StreamMessage = (kind, payload)
        for queue in list(self._global_subscribers):
            queue.put_nowait(message)

    def reject_if_active(self, key_prefix: str, *, action: str) -> None:
        """Raises `JOB_CONFLICT` if any unfinished job holds an exclusive key starting with `key_prefix`."""
        for job in self._jobs.values():
            if not job.is_finished and any(k.startswith(key_prefix) for k in job.exclusive_keys):
                raise UniLoomError(
                    ErrorCode.JOB_CONFLICT,
                    f"Cannot {action} while job '{job.title}' ({job.id}) is still running",
                    details={"conflicting_job_id": job.id, "exclusive_key_prefix": key_prefix},
                )

    async def submit(
        self,
        *,
        title: str,
        runner: JobRunner,
        exclusive_keys: set[str] | None = None,
        workspace_id: str | None = None,
    ) -> JobInfo:
        """Registers and starts a background job, raising `JOB_CONFLICT` on shutdown or key conflicts."""
        if self._is_shut_down:
            raise UniLoomError(ErrorCode.JOB_CONFLICT, "Job manager is shutting down")

        keys = set(exclusive_keys or set())

        if keys:
            for existing in self._jobs.values():
                if not existing.is_finished and (existing.exclusive_keys & keys):
                    raise UniLoomError(
                        ErrorCode.JOB_CONFLICT,
                        f"Job conflicts with active job '{existing.title}' ({existing.id})",
                        details={
                            "conflicting_job_id": existing.id,
                            "exclusive_keys": sorted(existing.exclusive_keys & keys),
                        },
                    )

        self._counter += 1
        job_id = f"job_{self._counter}"
        job = _ManagedJob(
            job_id=job_id,
            title=title,
            exclusive_keys=keys,
            broadcast=self._broadcast,
            workspace_id=workspace_id,
        )
        self._jobs[job_id] = job
        job._task = asyncio.create_task(self._execute(job, runner), name=f"uniloom-{job_id}")
        logger.info("Submitted job '{}' ({})", job_id, title)
        return job.to_info()

    async def _execute(self, job: _ManagedJob, runner: JobRunner) -> None:
        job.status = JobStatus.RUNNING
        job.started_at = datetime.now(UTC)
        job.emit_progress(JobEventKind.STARTED, message="Job started")
        ctx = JobContext(job)

        try:
            result = await runner(ctx)
            job.finish(
                JobStatus.COMPLETED,
                JobEventKind.COMPLETED,
                message=job.message or "Job completed",
                result=result or {},
            )
            logger.info("Job '{}' completed", job.id)
        except asyncio.CancelledError:
            job.finish(JobStatus.CANCELLED, JobEventKind.CANCELLED, message="Job cancelled")
            logger.info("Job '{}' cancelled", job.id)
            raise
        except UniLoomError as exc:
            job.finish(
                JobStatus.FAILED,
                JobEventKind.FAILED,
                message=exc.message,
                error=exc.message,
                error_code=exc.code,
            )
            logger.error("Job '{}' failed ({}): {}", job.id, exc.code.value, exc.message)
        except Exception as exc:
            job.finish(
                JobStatus.FAILED,
                JobEventKind.FAILED,
                message=str(exc),
                error=str(exc),
                error_code=ErrorCode.INTERNAL_ERROR,
            )
            logger.opt(exception=exc).error("Job '{}' failed unexpectedly", job.id)

    def get_job(self, job_id: str) -> JobInfo:
        """Returns the current `JobInfo` for a job ID or raises `JOB_NOT_FOUND`."""
        return self._require_job(job_id).to_info()

    def list_jobs(self) -> list[JobInfo]:
        """Returns snapshots for all registered jobs."""
        return [job.to_info() for job in self._jobs.values()]

    async def wait_for_job(self, job_id: str) -> JobInfo:
        """Awaits completion of a registered job and returns its final `JobInfo`."""
        job = self._require_job(job_id)
        if job._task is not None:
            try:
                await job._task
            except asyncio.CancelledError:
                if not job._task.cancelled():
                    raise
        return job.to_info()

    def cleanup_completed(self) -> int:
        """Removes finished jobs from the in-memory registry and broadcasts cleanup notifications."""
        finished_ids = [job_id for job_id, job in self._jobs.items() if job.is_finished]
        for job_id in finished_ids:
            del self._jobs[job_id]
        if finished_ids:
            self._broadcast(
                StreamEventKind.JOBS_CLEANED,
                JobsCleanedPayload(removed_ids=finished_ids, timestamp=datetime.now(UTC)),
            )
        logger.info("Cleaned up {} finished jobs", len(finished_ids))
        return len(finished_ids)

    async def subscribe_all(
        self,
        *,
        heartbeat_interval: float = 5.0,
    ) -> AsyncGenerator[StreamMessage, None]:
        """Streams an initial job snapshot followed by live job updates, cleanup events, and heartbeats."""
        queue: asyncio.Queue[StreamMessage | None] = asyncio.Queue()
        if not self._is_shut_down:
            self._global_subscribers.add(queue)
        snapshot = EventsSnapshotPayload(jobs=self.list_jobs(), timestamp=datetime.now(UTC))

        try:
            yield (StreamEventKind.SNAPSHOT, snapshot)
            if self._is_shut_down:
                return

            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=heartbeat_interval)
                except TimeoutError:
                    yield (StreamEventKind.HEARTBEAT, HeartbeatPayload(timestamp=datetime.now(UTC)))
                    continue
                if item is None:
                    break
                yield item
        finally:
            self._global_subscribers.discard(queue)

    async def shutdown(self) -> None:
        """Cancels active background tasks, marks pending jobs cancelled, and closes global stream subscribers."""
        self._is_shut_down = True
        active = [(job, job._task) for job in self._jobs.values() if job._task is not None and not job._task.done()]
        for _, task in active:
            task.cancel()
        if active:
            await asyncio.gather(*(task for _, task in active), return_exceptions=True)

        for job, _ in active:
            if not job.is_finished:
                job.finish(JobStatus.CANCELLED, JobEventKind.CANCELLED, message="Job cancelled")

        for queue in list(self._global_subscribers):
            queue.put_nowait(None)
