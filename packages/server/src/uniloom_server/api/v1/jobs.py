# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Thin HTTP routes for asynchronous job listing, inspection, and cleanup."""

from fastapi import APIRouter
from pydantic import BaseModel
from uniloom_core.models import JobInfo

from uniloom_server.deps import AppCtxDep

router = APIRouter(prefix="/jobs", tags=["jobs"])


class CleanupJobsResponse(BaseModel):
    """Response envelope reporting how many finished jobs were removed."""

    removed: int


@router.get("")
async def list_jobs(ctx: AppCtxDep) -> list[JobInfo]:
    """Lists all registered jobs and their current status."""
    return ctx.jobs.list_jobs()


@router.post("/cleanup")
async def cleanup_jobs(ctx: AppCtxDep) -> CleanupJobsResponse:
    """Removes completed, failed, and cancelled jobs from the in-memory registry."""
    return CleanupJobsResponse(removed=ctx.jobs.cleanup_completed())


@router.get("/{job_id}")
async def get_job(job_id: str, ctx: AppCtxDep) -> JobInfo:
    """Gets current status details for a single job."""
    return ctx.jobs.get_job(job_id)
