# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Application service for container indexing, asset queries, live preview, and batch export."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any

from uniloom_core.context import WorkspaceRegistry
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.assets import (
    AssetObjectListInput,
    AssetObjectRecord,
    ContainerListInput,
    ContainerRecord,
    ExportAssetsInput,
    ExportAssetsResult,
    IndexSnapshotInput,
    IndexSnapshotResult,
    LogicalAssetDetail,
    LogicalAssetListInput,
    LogicalAssetRecord,
    ObjectClassListInput,
    ObjectClassSummary,
    ObjectDependenciesResult,
)
from uniloom_core.models.vfs import PaginatedResult
from uniloom_core.pipeline.exporter import export_logical_assets, validate_export_output_dir
from uniloom_core.pipeline.indexer import index_snapshot
from uniloom_core.pipeline.jobs import JobContext, JobManager
from uniloom_core.plugins.protocols import AssetPipelineHandler, PreviewPayload
from uniloom_core.plugins.registry import PluginRegistry
from uniloom_core.storage.workspace_store import WorkspaceStore


def _render_preview_sync(
    store: WorkspaceStore,
    handler: AssetPipelineHandler,
    loc: tuple[str, str] | None,
    asset: LogicalAssetDetail,
) -> PreviewPayload:
    source_path = store.resolve_blob_path(loc[0], loc[1]) if loc is not None else None
    if source_path is None:
        raise UniLoomError(
            ErrorCode.CONTAINER_NOT_FOUND,
            f"Source container mount not found for asset {asset.id}: {asset.source_vpath}",
            details={"asset_id": asset.id, "source_vpath": asset.source_vpath},
        )
    try:
        raw_bytes = source_path.read_bytes()
    except OSError as exc:
        raise UniLoomError(
            ErrorCode.CONTAINER_NOT_FOUND,
            f"Source container file unreadable for asset {asset.id}: {asset.source_vpath}",
            details={"asset_id": asset.id, "source_vpath": asset.source_vpath, "reason": str(exc)},
        ) from exc

    data = handler.transform_stream(asset.source_vpath, raw_bytes)
    return handler.render_preview(asset.source_vpath, data, asset)


class AssetService:
    """Serves container indexing, object/dependency inspection, logical asset search, preview, and export."""

    def __init__(
        self,
        registry: WorkspaceRegistry,
        plugins: PluginRegistry,
        job_manager: JobManager,
    ) -> None:
        self._registry = registry
        self._plugins = plugins
        self._job_manager = job_manager

    async def start_index_job(
        self,
        workspace_id: str,
        data: IndexSnapshotInput | None = None,
    ) -> IndexSnapshotResult:
        """Submits an asynchronous job to parse containers and build logical assets for a snapshot."""
        params = data or IndexSnapshotInput()

        async with self._registry.lock_workspace(workspace_id) as handle:
            snapshot_id = await handle.resolve_snapshot_id(params.snapshot_id)
            plugin_id = handle.store.config.plugin_id
            handler = self._plugins.resolve_handler(plugin_id)

            async def _runner(job_ctx: JobContext) -> dict[str, Any]:
                summary = await index_snapshot(
                    store=handle.store,
                    db=handle.db,
                    handler=handler,
                    plugin_id=plugin_id,
                    snapshot_id=snapshot_id,
                    job_ctx=job_ctx,
                )
                return asdict(summary)

            job_info = await self._job_manager.submit(
                title=f"Index snapshot '{snapshot_id}'",
                runner=_runner,
                exclusive_keys={handle.pipeline_job_key},
                workspace_id=workspace_id,
            )
            return IndexSnapshotResult(
                job_id=job_info.id,
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                message="Snapshot indexing job started",
            )

    async def list_containers(
        self,
        workspace_id: str,
        data: ContainerListInput,
    ) -> PaginatedResult[ContainerRecord]:
        """Lists indexed containers in a snapshot with offset/limit pagination."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
        items, total = await handle.db.list_containers(
            snapshot_id=snapshot_id,
            status=data.status,
            container_type=data.container_type,
            query=data.query.strip(),
            offset=data.offset,
            limit=data.limit,
        )
        return PaginatedResult.from_page(items, total=total, offset=data.offset, limit=data.limit)

    async def list_object_classes(
        self,
        workspace_id: str,
        data: ObjectClassListInput,
    ) -> list[ObjectClassSummary]:
        """Lists distinct native object classes and counts in a snapshot or container."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
        return await handle.db.list_asset_object_classes(
            snapshot_id=snapshot_id,
            container_id=data.container_id,
        )

    async def list_objects(
        self,
        workspace_id: str,
        data: AssetObjectListInput,
    ) -> PaginatedResult[AssetObjectRecord]:
        """Lists native objects in a snapshot with optional container, class, and name filters."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
        items, total = await handle.db.list_asset_objects(
            snapshot_id=snapshot_id,
            container_id=data.container_id,
            class_name=data.class_name,
            query=data.query,
            offset=data.offset,
            limit=data.limit,
        )
        return PaginatedResult.from_page(items, total=total, offset=data.offset, limit=data.limit)

    async def get_object_dependencies(
        self,
        workspace_id: str,
        object_id: int,
        *,
        snapshot_id: str | None = None,
    ) -> ObjectDependenciesResult:
        """Returns outgoing and incoming technical dependency edges resolved in a snapshot."""
        handle = self._registry.require(workspace_id)
        resolved_snap = await handle.resolve_snapshot_id(snapshot_id)
        return await handle.db.get_object_dependencies(snapshot_id=resolved_snap, object_id=object_id)

    async def list_logical_assets(
        self,
        workspace_id: str,
        data: LogicalAssetListInput,
    ) -> PaginatedResult[LogicalAssetRecord]:
        """Lists or searches snapshot logical assets with offset/limit pagination."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
        items, total = await handle.db.list_logical_assets(
            snapshot_id=snapshot_id,
            asset_type=data.asset_type,
            query=data.query,
            offset=data.offset,
            limit=data.limit,
        )
        return PaginatedResult.from_page(items, total=total, offset=data.offset, limit=data.limit)

    async def get_logical_asset(self, workspace_id: str, asset_id: int) -> LogicalAssetDetail:
        """Gets detailed metadata and member objects for a single logical asset."""
        handle = self._registry.require(workspace_id)
        detail = await handle.db.get_logical_asset_detail(asset_id)
        if detail is None:
            raise UniLoomError(
                ErrorCode.ASSET_NOT_FOUND,
                f"Logical asset not found: {asset_id}",
                details={"workspace_id": workspace_id, "asset_id": asset_id},
            )
        return detail

    async def render_preview(self, workspace_id: str, asset_id: int) -> PreviewPayload:
        """Renders an in-memory media preview payload for a logical asset."""
        detail = await self.get_logical_asset(workspace_id, asset_id)
        if not detail.previewable:
            raise UniLoomError(
                ErrorCode.PREVIEW_UNSUPPORTED,
                f"Preview is not supported for asset '{detail.name}' ({detail.asset_type.value})",
                details={"asset_id": asset_id, "asset_type": detail.asset_type.value},
            )

        handle = self._registry.require(workspace_id)
        handler = self._plugins.resolve_handler(detail.plugin_id)
        loc = await handle.db.get_snapshot_file_location(detail.snapshot_id, detail.source_vpath)
        return await asyncio.to_thread(_render_preview_sync, handle.store, handler, loc, detail)

    async def start_export_job(
        self,
        workspace_id: str,
        data: ExportAssetsInput,
    ) -> ExportAssetsResult:
        """Submits an asynchronous batch export job for selected or filtered logical assets."""
        async with self._registry.lock_workspace(workspace_id) as handle:
            snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
            resolved_out = await asyncio.to_thread(validate_export_output_dir, handle.store, data.output_dir)

            async def _runner(job_ctx: JobContext) -> dict[str, Any]:
                summary = await export_logical_assets(
                    store=handle.store,
                    db=handle.db,
                    plugins=self._plugins,
                    snapshot_id=snapshot_id,
                    output_dir=resolved_out,
                    asset_ids=data.asset_ids,
                    asset_type=data.asset_type,
                    query=data.query,
                    job_ctx=job_ctx,
                )
                return asdict(summary)

            job_info = await self._job_manager.submit(
                title=f"Export assets from '{snapshot_id}'",
                runner=_runner,
                exclusive_keys={handle.pipeline_job_key},
                workspace_id=workspace_id,
            )
            return ExportAssetsResult(
                job_id=job_info.id,
                workspace_id=workspace_id,
                snapshot_id=snapshot_id,
                output_dir=str(resolved_out),
                message="Asset export job started",
            )
