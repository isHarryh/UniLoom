# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Application service for workspace lifecycle, mounts, snapshots, and local scans."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from typing import Any

from loguru import logger

from uniloom_core.context import WorkspaceHandle, WorkspaceRegistry
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.domain import SnapshotRecord
from uniloom_core.models.workspace import (
    AddMountInput,
    MountConfig,
    OpenWorkspaceInput,
    ScanWorkspaceInput,
    ScanWorkspaceResult,
    WorkspaceSummary,
)
from uniloom_core.pipeline.indexer import index_snapshot
from uniloom_core.pipeline.jobs import JobContext, JobManager
from uniloom_core.pipeline.scanner import scan_local_mounts
from uniloom_core.plugins.registry import PluginRegistry
from uniloom_core.storage.database import WorkspaceDatabase
from uniloom_core.storage.workspace_store import WorkspaceStore


class WorkspaceService:
    """Manages opening/closing workspaces, read-only mounts, snapshots, and index scan jobs."""

    def __init__(
        self,
        registry: WorkspaceRegistry,
        plugins: PluginRegistry,
        job_manager: JobManager,
    ) -> None:
        self._registry = registry
        self._plugins = plugins
        self._job_manager = job_manager
        self._open_lock = asyncio.Lock()

    async def open_workspace(self, data: OpenWorkspaceInput) -> WorkspaceSummary:
        """Opens or initializes a `.uniloom/` workspace and registers it in the runtime."""
        if not data.workspace_dir.strip():
            raise UniLoomError(
                ErrorCode.WORKSPACE_INVALID_PATH,
                "Workspace directory path must not be empty",
                details={"path": data.workspace_dir},
            )

        async with self._open_lock:
            resolved_dir = await asyncio.to_thread(lambda: Path(data.workspace_dir).expanduser().resolve())
            existing = self._registry.find_by_dir(resolved_dir)
            if existing is not None:
                async with existing.lock:
                    if data.mount_self or data.mounts:
                        self._job_manager.reject_if_active(
                            existing.job_key_prefix,
                            action=f"modify mounts of workspace '{existing.workspace_id}'",
                        )
                        await asyncio.to_thread(
                            existing.store.apply_mounts,
                            mount_self=data.mount_self,
                            mounts=data.mounts,
                            ignore_duplicate=True,
                        )
                    return await existing.to_summary()

            store = await asyncio.to_thread(
                WorkspaceStore.open_or_create,
                data.workspace_dir,
                name=data.name,
                create_if_missing=data.create_if_missing,
                mount_self=data.mount_self,
                initial_mounts=data.mounts,
            )
            db = WorkspaceDatabase(store.db_path)
            handle = WorkspaceHandle(store=store, db=db)
            try:
                await db.initialize()
                summary = await handle.to_summary()
                self._registry.register(handle)
                return summary
            except Exception:
                await db.close()
                raise

    async def list_workspaces(self) -> list[WorkspaceSummary]:
        """Lists all currently open workspaces."""
        return [await handle.to_summary() for handle in self._registry.list_all()]

    async def get_workspace(self, workspace_id: str) -> WorkspaceSummary:
        """Gets summary information for an open workspace."""
        handle = self._registry.require(workspace_id)
        return await handle.to_summary()

    async def close_workspace(self, workspace_id: str) -> None:
        """Closes a workspace and releases its SQLite connection, rejecting if workspace jobs are active."""
        async with self._registry.lock_workspace(workspace_id) as handle:
            self._job_manager.reject_if_active(
                handle.job_key_prefix,
                action=f"close workspace '{workspace_id}'",
            )
            self._registry.pop(workspace_id)
            await handle.db.close()
            logger.info("Closed workspace '{}'", workspace_id)

    async def add_mount(self, workspace_id: str, data: AddMountInput) -> MountConfig:
        """Attaches a read-only local directory mount to an open workspace."""
        async with self._registry.lock_workspace(workspace_id) as handle:
            self._job_manager.reject_if_active(
                handle.job_key_prefix,
                action=f"modify mounts of workspace '{workspace_id}'",
            )
            return await asyncio.to_thread(handle.store.add_mount, data)

    async def remove_mount(self, workspace_id: str, mount_id: str) -> None:
        """Removes a mount from an open workspace."""
        async with self._registry.lock_workspace(workspace_id) as handle:
            self._job_manager.reject_if_active(
                handle.job_key_prefix,
                action=f"modify mounts of workspace '{workspace_id}'",
            )
            await asyncio.to_thread(handle.store.remove_mount, mount_id)

    async def list_snapshots(self, workspace_id: str) -> list[SnapshotRecord]:
        """Lists all snapshots stored in a workspace."""
        handle = self._registry.require(workspace_id)
        return await handle.db.list_snapshots()

    async def activate_snapshot(self, workspace_id: str, snapshot_id: str) -> SnapshotRecord:
        """Activates a specific snapshot as the workspace's active view."""
        handle = self._registry.require(workspace_id)
        return await handle.db.activate_snapshot(snapshot_id)

    async def start_scan_job(
        self,
        workspace_id: str,
        data: ScanWorkspaceInput | None = None,
    ) -> ScanWorkspaceResult:
        """Submits an asynchronous job to scan mounted local directories into a new snapshot."""
        params = data or ScanWorkspaceInput()

        async with self._registry.lock_workspace(workspace_id) as handle:
            plugin_id = handle.store.config.plugin_id
            handler = self._plugins.resolve_handler(plugin_id) if params.auto_index else None

            async def _runner(job_ctx: JobContext) -> dict[str, Any]:
                snapshot = await scan_local_mounts(
                    store=handle.store,
                    db=handle.db,
                    job_ctx=job_ctx,
                    label=params.label,
                    version_tag=params.version_tag,
                )
                result: dict[str, Any] = {
                    "workspace_id": workspace_id,
                    "snapshot_id": snapshot.id,
                    "file_count": snapshot.metadata.get("file_count", 0),
                    "folder_count": snapshot.metadata.get("folder_count", 0),
                }
                if handler is not None:
                    index_summary = await index_snapshot(
                        store=handle.store,
                        db=handle.db,
                        handler=handler,
                        plugin_id=plugin_id,
                        snapshot_id=snapshot.id,
                        job_ctx=job_ctx,
                    )
                    result.update(asdict(index_summary))
                return result

            job_info = await self._job_manager.submit(
                title=f"Scan workspace '{handle.store.config.name}'",
                runner=_runner,
                exclusive_keys={handle.pipeline_job_key},
            )
            return ScanWorkspaceResult(
                job_id=job_info.id,
                workspace_id=workspace_id,
                message="Workspace scan job started",
            )
