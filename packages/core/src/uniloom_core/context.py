# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Standalone application runtime context decoupled from web frameworks."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.workspace import WorkspaceSummary
from uniloom_core.pipeline.jobs import JobManager
from uniloom_core.plugins.registry import PluginRegistry
from uniloom_core.storage.database import WorkspaceDatabase
from uniloom_core.storage.workspace_store import WorkspaceStore


@dataclass(slots=True)
class WorkspaceHandle:
    """Runtime handle binding an open `WorkspaceStore`, `WorkspaceDatabase`, and lifecycle lock."""

    store: WorkspaceStore
    db: WorkspaceDatabase
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def workspace_id(self) -> str:
        """Returns the workspace identifier."""
        return self.store.config.id

    @property
    def job_key_prefix(self) -> str:
        """Returns the exclusive key prefix shared by all jobs targeting this workspace."""
        return f"workspace:{self.workspace_id}:"

    @property
    def pipeline_job_key(self) -> str:
        """Returns the shared exclusive job key for this workspace's pipelines."""
        return f"{self.job_key_prefix}pipeline"

    async def resolve_snapshot_id(self, requested_id: str | None) -> str:
        """Resolves an explicit or currently active snapshot ID for this workspace."""
        return await self.db.resolve_snapshot_id(requested_id, workspace_id=self.workspace_id)

    async def to_summary(self) -> WorkspaceSummary:
        """Builds a public `WorkspaceSummary` from the store configuration and active snapshot."""
        active = await self.db.get_active_snapshot()
        cfg = self.store.config
        return WorkspaceSummary(
            id=cfg.id,
            name=cfg.name,
            workspace_dir=str(self.store.workspace_dir),
            plugin_id=cfg.plugin_id,
            mounts=list(cfg.mounts),
            active_snapshot_id=active.id if active is not None else None,
            created_at=cfg.created_at,
        )


class WorkspaceRegistry:
    """In-memory registry of currently open workspaces keyed by workspace ID."""

    def __init__(self) -> None:
        self._handles: dict[str, WorkspaceHandle] = {}

    def register(self, handle: WorkspaceHandle) -> None:
        """Registers an open workspace handle, rejecting duplicate workspace IDs."""
        existing = self._handles.get(handle.workspace_id)
        if existing is not None:
            raise UniLoomError(
                ErrorCode.WORKSPACE_ALREADY_OPEN,
                f"Workspace ID '{handle.workspace_id}' is already open at {existing.store.workspace_dir}",
                details={"workspace_id": handle.workspace_id, "existing_dir": str(existing.store.workspace_dir)},
            )
        self._handles[handle.workspace_id] = handle

    def require(self, workspace_id: str) -> WorkspaceHandle:
        """Gets an open workspace handle or raises `WORKSPACE_NOT_FOUND`."""
        handle = self._handles.get(workspace_id)
        if handle is None:
            raise UniLoomError(
                ErrorCode.WORKSPACE_NOT_FOUND,
                f"Workspace is not open: {workspace_id}",
                details={"workspace_id": workspace_id},
            )
        return handle

    @asynccontextmanager
    async def lock_workspace(self, workspace_id: str) -> AsyncGenerator[WorkspaceHandle, None]:
        """Acquires the workspace lock and verifies the handle is still open."""
        handle = self.require(workspace_id)
        async with handle.lock:
            yield self.require(workspace_id)

    def find_by_dir(self, resolved_dir: Path) -> WorkspaceHandle | None:
        """Finds an open workspace handle matching an already-resolved directory path."""
        for handle in self._handles.values():
            if handle.store.workspace_dir == resolved_dir:
                return handle
        return None

    def pop(self, workspace_id: str) -> WorkspaceHandle:
        """Removes and returns an open workspace handle or raises `WORKSPACE_NOT_FOUND`."""
        handle = self.require(workspace_id)
        del self._handles[workspace_id]
        return handle

    def drain(self) -> list[WorkspaceHandle]:
        """Removes and returns all registered workspace handles."""
        handles = list(self._handles.values())
        self._handles.clear()
        return handles

    def list_all(self) -> list[WorkspaceHandle]:
        """Returns all open workspace handles."""
        return list(self._handles.values())


class AppContext:
    """Standalone runtime aggregating workspace registry, plugins, jobs, and services."""

    def __init__(self, *, discover_plugins: bool = True) -> None:
        from uniloom_core.services.asset_service import AssetService
        from uniloom_core.services.plugin_service import PluginService
        from uniloom_core.services.vfs_service import VfsService
        from uniloom_core.services.workspace_service import WorkspaceService

        self.registry = WorkspaceRegistry()
        self.plugin_registry = PluginRegistry()
        if discover_plugins:
            self.plugin_registry.discover()
        self.jobs = JobManager()
        self.workspaces = WorkspaceService(self.registry, self.plugin_registry, self.jobs)
        self.vfs = VfsService(self.registry)
        self.plugins = PluginService(self.registry, self.plugin_registry, self.jobs)
        self.assets = AssetService(self.registry, self.plugin_registry, self.jobs)

    @classmethod
    @asynccontextmanager
    async def create(cls, *, discover_plugins: bool = True) -> AsyncGenerator[AppContext, None]:
        """Creates and manages an `AppContext` lifecycle without any HTTP framework."""
        ctx = cls(discover_plugins=discover_plugins)
        logger.info("UniLoom AppContext initialized")
        try:
            yield ctx
        finally:
            await ctx.close()

    async def close(self) -> None:
        """Gracefully stops active jobs and closes all open workspace databases."""
        await self.jobs.shutdown()
        for handle in self.registry.drain():
            try:
                await handle.db.close()
            except Exception as exc:
                logger.opt(exception=exc).error("Failed to close workspace '{}'", handle.workspace_id)
        logger.info("UniLoom AppContext closed")
