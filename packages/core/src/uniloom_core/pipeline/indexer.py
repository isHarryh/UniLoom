# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Snapshot container indexing pipeline with content-hash reuse and fault isolation."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from uniloom_core.models.assets import AssetObjectRecord, ContainerRecord, ContainerStatus, ContainerType
from uniloom_core.pipeline.jobs import JobContext
from uniloom_core.plugins.protocols import (
    AssetPipelineHandler,
    ParsedContainerResult,
)
from uniloom_core.storage.asset_repo import StagedLogicalAsset
from uniloom_core.storage.database import SnapshotFileForIndex, WorkspaceDatabase
from uniloom_core.storage.workspace_store import WorkspaceStore

_HASH_CHUNK_SIZE = 65536
_INDEX_BATCH_SIZE = 100
_STAGE_BATCH_FILES = 1000


@dataclass(slots=True)
class IndexSnapshotSummary:
    """Aggregated counts produced after indexing a snapshot."""

    snapshot_id: str
    plugin_id: str | None
    total_files: int
    indexed_containers: int
    reused_containers: int
    failed_containers: int
    object_count: int
    logical_asset_count: int


def _compute_file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_HASH_CHUNK_SIZE):
            hasher.update(chunk)
    return hasher.hexdigest()


def _parse_file_sync(
    handler: AssetPipelineHandler,
    plugin_id: str | None,
    vpath: str,
    file_path: Path,
) -> ParsedContainerResult:
    raw_bytes = file_path.read_bytes()
    try:
        transformed = handler.transform_stream(vpath, raw_bytes)
        return handler.parse_container(vpath, transformed)
    except Exception as exc:
        logger.opt(exception=exc).warning("Handler '{}' failed parsing '{}'", plugin_id or "built-in", vpath)
        return ParsedContainerResult(
            container_type=ContainerType.UNKNOWN,
            status=ContainerStatus.FAILED,
            error_message=f"{type(exc).__name__}: {exc}",
        )


async def index_snapshot(
    *,
    store: WorkspaceStore,
    db: WorkspaceDatabase,
    handler: AssetPipelineHandler,
    plugin_id: str | None,
    snapshot_id: str,
    job_ctx: JobContext,
) -> IndexSnapshotSummary:
    """Indexes all files in a snapshot using the resolved pipeline handler with content-hash reuse."""
    mount_roots = await asyncio.to_thread(store.get_mount_roots)
    files = await db.list_snapshot_files_for_indexing(snapshot_id)
    total_files = len(files)
    progress_total = max(total_files, 1)
    job_ctx.update_progress(0, progress_total, message=f"Indexing {total_files} file(s)...")

    pending_bindings: list[tuple[int, int]] = []
    pending_logical_assets: list[StagedLogicalAsset] = []
    pending_files = 0
    seen_container_ids: set[int] = set()
    indexed_containers = 0
    reused_containers = 0
    failed_containers = 0
    object_count = 0
    logical_asset_count = 0

    await db.begin_snapshot_index_staging()
    try:
        for batch_start in range(0, total_files, _INDEX_BATCH_SIZE):
            chunk = files[batch_start : batch_start + _INDEX_BATCH_SIZE]
            sha_updates: list[tuple[int, str]] = []
            parsed_new_by_sha: dict[str, ParsedContainerResult] = {}
            chunk_entries: list[
                tuple[SnapshotFileForIndex, str, tuple[ContainerRecord, list[AssetObjectRecord]] | None]
            ] = []

            for idx, item in enumerate(chunk, start=batch_start + 1):
                local_file = store.resolve_blob_path(item.mount_id, item.local_path, mount_roots=mount_roots)
                if local_file is None:
                    failed_containers += 1
                    job_ctx.warn(f"Mount unavailable for '{item.vpath}'")
                else:
                    try:
                        content_sha256 = item.sha256
                        if content_sha256 is None:
                            content_sha256 = await asyncio.to_thread(_compute_file_sha256, local_file)
                            sha_updates.append((item.blob_id, content_sha256))

                        if content_sha256 in parsed_new_by_sha:
                            reused_containers += 1
                            chunk_entries.append((item, content_sha256, None))
                        else:
                            cached = await db.get_container_by_hash(content_sha256, plugin_id)
                            if cached is not None:
                                reused_containers += 1
                                chunk_entries.append((item, content_sha256, cached))
                            else:
                                parsed = await asyncio.to_thread(
                                    _parse_file_sync, handler, plugin_id, item.vpath, local_file
                                )
                                parsed_new_by_sha[content_sha256] = parsed
                                indexed_containers += 1
                                chunk_entries.append((item, content_sha256, None))
                    except OSError as exc:
                        failed_containers += 1
                        job_ctx.warn(f"Failed to read source file '{item.vpath}': {exc}")

                job_ctx.update_progress(idx, progress_total, message=f"Processed {idx}/{total_files}: {item.vpath}")

            saved_map = (
                await db.save_indexed_batch(
                    blob_sha256_updates=sha_updates,
                    plugin_id=plugin_id,
                    parsed_items=list(parsed_new_by_sha.items()),
                )
                if sha_updates or parsed_new_by_sha
                else {}
            )

            for item, content_sha256, cached_pair in chunk_entries:
                container, objects = cached_pair if cached_pair is not None else saved_map[content_sha256]
                pending_bindings.append((item.virtual_file_id, container.id))
                if container.status == ContainerStatus.FAILED:
                    failed_containers += 1
                    job_ctx.warn(f"Container parse failed for '{item.vpath}': {container.error_message}")
                    continue

                if container.id not in seen_container_ids:
                    seen_container_ids.add(container.id)
                    object_count += len(objects)

                try:
                    assembled = await asyncio.to_thread(handler.assemble_logical_assets, item.vpath, container, objects)
                except Exception as exc:
                    failed_containers += 1
                    logger.opt(exception=exc).warning(
                        "Handler '{}' failed assembling '{}'", plugin_id or "built-in", item.vpath
                    )
                    job_ctx.warn(f"Logical asset assembly failed for '{item.vpath}': {exc}")
                else:
                    obj_keys_by_id = {obj.id: (obj.cab_name, obj.path_id) for obj in objects}
                    for asset in assembled:
                        primary = next((m for m in asset.members if m.role == "primary"), None)
                        primary_id = primary.object_id if primary is not None else None
                        cab_pid = obj_keys_by_id.get(primary_id) if primary_id is not None else None
                        pending_logical_assets.append(
                            StagedLogicalAsset(
                                virtual_file_id=item.virtual_file_id,
                                asset=asset,
                                primary_object_id=primary_id,
                                primary_cab_name=cab_pid[0] if cab_pid is not None else None,
                                primary_path_id=cab_pid[1] if cab_pid is not None else None,
                            )
                        )
                    logical_asset_count += len(assembled)

            pending_files += len(chunk)
            if pending_files >= _STAGE_BATCH_FILES:
                if pending_bindings or pending_logical_assets:
                    job_ctx.update_message(
                        f"Staging {len(pending_logical_assets)} logical asset(s) "
                        f"({batch_start + len(chunk)}/{total_files} files)..."
                    )
                    await db.stage_snapshot_index_batch(
                        bindings=pending_bindings,
                        staged_assets=pending_logical_assets,
                    )
                    pending_bindings.clear()
                    pending_logical_assets.clear()
                pending_files = 0

        if pending_bindings or pending_logical_assets:
            await db.stage_snapshot_index_batch(
                bindings=pending_bindings,
                staged_assets=pending_logical_assets,
            )
            pending_bindings.clear()
            pending_logical_assets.clear()

        job_ctx.update_message(f"Saving {logical_asset_count} logical asset(s) to snapshot index...")
        await db.commit_snapshot_index_staging(snapshot_id=snapshot_id, plugin_id=plugin_id)
    finally:
        await db.cleanup_snapshot_index_staging()

    job_ctx.update_progress(
        progress_total,
        progress_total,
        message=(
            f"Indexed snapshot '{snapshot_id}': {indexed_containers} parsed, "
            f"{reused_containers} reused, {failed_containers} failed, {logical_asset_count} assets"
        ),
    )
    logger.info(
        "Indexed snapshot '{}' with handler '{}' (parsed={}, reused={}, failed={}, objects={}, assets={})",
        snapshot_id,
        plugin_id or "built-in",
        indexed_containers,
        reused_containers,
        failed_containers,
        object_count,
        logical_asset_count,
    )
    return IndexSnapshotSummary(
        snapshot_id=snapshot_id,
        plugin_id=plugin_id,
        total_files=total_files,
        indexed_containers=indexed_containers,
        reused_containers=reused_containers,
        failed_containers=failed_containers,
        object_count=object_count,
        logical_asset_count=logical_asset_count,
    )
