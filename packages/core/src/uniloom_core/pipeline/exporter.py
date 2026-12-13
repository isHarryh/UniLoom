# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Asynchronous batch export pipeline with safe filename sanitization and deduplication."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.assets import LogicalAssetDetail, LogicalAssetType
from uniloom_core.pipeline.jobs import JobContext
from uniloom_core.plugins.protocols import AssetPipelineHandler, ExportItem
from uniloom_core.plugins.registry import PluginRegistry
from uniloom_core.storage.database import WorkspaceDatabase
from uniloom_core.storage.workspace_store import WorkspaceStore

_INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1F]')


@dataclass(slots=True)
class ExportBatchSummary:
    """Aggregated outcome of a batch export job."""

    snapshot_id: str
    output_dir: str
    exported_files: int
    skipped_duplicates: int
    failed_assets: int
    files: list[str]


def _sanitize_segment(raw: str, *, fallback: str = "unnamed") -> str:
    cleaned = _INVALID_FILENAME_RE.sub("#", raw.strip()).strip(".")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned


def _hash_bytes(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=32).digest()


def _write_export_item_safe(base_dir: Path, item: ExportItem) -> Path | None:
    """Writes an export item safely, returning `None` if an identical file already exists."""
    rel_parts = [_sanitize_segment(p) for p in Path(item.relative_dir).parts if p not in {"", ".", "..", "/", "\\"}]
    dest_dir = base_dir.joinpath(*rel_parts) if rel_parts else base_dir
    dest_dir.mkdir(parents=True, exist_ok=True)

    path_obj = Path(item.filename)
    stem = _sanitize_segment(path_obj.stem, fallback="asset")
    ext = _INVALID_FILENAME_RE.sub("", path_obj.suffix)

    target_hash = _hash_bytes(item.data)
    candidate = dest_dir / f"{stem}{ext}"
    counter = 0
    while candidate.exists():
        if candidate.is_file():
            try:
                if _hash_bytes(candidate.read_bytes()) == target_hash:
                    return None
            except OSError:
                pass
        candidate = dest_dir / f"{stem}${counter}{ext}"
        counter += 1

    candidate.write_bytes(item.data)
    return candidate


def validate_export_output_dir(store: WorkspaceStore, output_dir: str) -> Path:
    """Validates and resolves an export destination directory, blocking mounted roots and `.uniloom/`."""
    if not output_dir.strip():
        raise UniLoomError(ErrorCode.EXPORT_INVALID_PATH, "Export output directory must not be empty")

    resolved = store.resolve_path(output_dir)
    if resolved.exists() and not resolved.is_dir():
        raise UniLoomError(
            ErrorCode.EXPORT_INVALID_PATH,
            f"Export path exists and is not a directory: {resolved}",
            details={"output_dir": str(resolved)},
        )

    meta_dir = store.metadata_dir.resolve()
    if resolved == meta_dir or meta_dir in resolved.parents:
        raise UniLoomError(
            ErrorCode.EXPORT_INVALID_PATH,
            f"Cannot export inside workspace metadata directory: {meta_dir}",
            details={"output_dir": str(resolved)},
        )

    for mount in store.config.mounts:
        mount_root = store.resolve_mount_path(mount)
        if resolved == mount_root or mount_root in resolved.parents:
            raise UniLoomError(
                ErrorCode.EXPORT_INVALID_PATH,
                f"Cannot export into mounted source directory: {mount_root}",
                details={"output_dir": str(resolved), "mount_id": mount.id},
            )

    return resolved


def _export_group_sync(
    handler: AssetPipelineHandler,
    vpath: str,
    source_path: Path,
    assets: list[LogicalAssetDetail],
    output_dir: Path,
) -> tuple[list[str], int, list[tuple[int, str]]]:
    raw_bytes = source_path.read_bytes()
    data = handler.transform_stream(vpath, raw_bytes)
    outcomes = handler.extract_export_batch(vpath, data, assets)

    written: list[str] = []
    skipped = 0
    errors: list[tuple[int, str]] = []
    for outcome in outcomes:
        if outcome.error is not None:
            errors.append((outcome.asset_id, outcome.error))
            continue
        for item in outcome.items:
            try:
                saved_path = _write_export_item_safe(output_dir, item)
            except OSError as exc:
                errors.append((outcome.asset_id, f"{type(exc).__name__}: {exc}"))
                break
            if saved_path is None:
                skipped += 1
            else:
                written.append(saved_path.relative_to(output_dir).as_posix())
    return written, skipped, errors


async def export_logical_assets(
    *,
    store: WorkspaceStore,
    db: WorkspaceDatabase,
    plugins: PluginRegistry,
    snapshot_id: str,
    output_dir: Path,
    asset_ids: list[int] | None,
    asset_type: LogicalAssetType | None,
    query: str,
    job_ctx: JobContext,
) -> ExportBatchSummary:
    """Exports selected logical assets from a snapshot to a validated local directory."""
    mount_roots = await asyncio.to_thread(store.get_mount_roots)
    assets = await db.list_logical_asset_details_for_export(
        snapshot_id=snapshot_id,
        asset_ids=asset_ids,
        asset_type=asset_type,
        query=query,
    )
    total = len(assets)
    progress_total = max(total, 1)
    await asyncio.to_thread(output_dir.mkdir, parents=True, exist_ok=True)
    job_ctx.update_progress(0, progress_total, message=f"Exporting {total} asset(s)...")

    grouped: dict[tuple[str, str | None], list[LogicalAssetDetail]] = defaultdict(list)
    for asset in assets:
        grouped[(asset.source_vpath, asset.plugin_id)].append(asset)

    done = 0
    written_files: list[str] = []
    skipped_duplicates = 0
    failed_assets = 0

    for (vpath, plugin_id), group_assets in grouped.items():
        loc = await db.get_snapshot_file_location(snapshot_id, vpath)
        source_path = store.resolve_blob_path(loc[0], loc[1], mount_roots=mount_roots) if loc is not None else None
        if source_path is None:
            failed_assets += len(group_assets)
            job_ctx.warn(f"Missing source mount for export: '{vpath}'", data={"vpath": vpath})
            done += len(group_assets)
            job_ctx.update_progress(done, progress_total, message=f"Exported {done}/{total} asset(s)")
            continue

        try:
            handler = plugins.resolve_handler(plugin_id)
            written, skipped, errors = await asyncio.to_thread(
                _export_group_sync,
                handler,
                vpath,
                source_path,
                group_assets,
                output_dir,
            )
            written_files.extend(written)
            skipped_duplicates += skipped
            for aid, err_msg in errors:
                failed_assets += 1
                job_ctx.warn(f"Failed to export asset {aid}: {err_msg}", data={"asset_id": aid, "vpath": vpath})
        except Exception as exc:
            failed_assets += len(group_assets)
            logger.opt(exception=exc).warning(
                "Failed exporting container '{}' with handler '{}'", vpath, plugin_id or "built-in"
            )
            job_ctx.warn(f"Failed to export container '{vpath}': {exc}", data={"vpath": vpath})

        done += len(group_assets)
        job_ctx.update_progress(done, progress_total, message=f"Exported {done}/{total} asset(s)")

    job_ctx.update_progress(
        progress_total,
        progress_total,
        message=(
            f"Export complete: {len(written_files)} file(s) written, "
            f"{skipped_duplicates} duplicate(s) skipped, {failed_assets} failed"
        ),
    )
    logger.info(
        "Exported snapshot '{}' to {} (written={}, skipped={}, failed={})",
        snapshot_id,
        output_dir,
        len(written_files),
        skipped_duplicates,
        failed_assets,
    )
    return ExportBatchSummary(
        snapshot_id=snapshot_id,
        output_dir=str(output_dir),
        exported_files=len(written_files),
        skipped_duplicates=skipped_duplicates,
        failed_assets=failed_assets,
        files=written_files,
    )
