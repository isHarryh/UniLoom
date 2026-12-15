# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Thin HTTP routes for snapshot indexing, containers, native objects, dependencies, assets, previews, and exports."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query, Response
from uniloom_core.models import (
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
    PaginatedResult,
)

from uniloom_server.deps import AppCtxDep

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["assets"])


@router.post("/snapshots/index", status_code=202)
async def index_snapshot(
    workspace_id: str,
    ctx: AppCtxDep,
    body: IndexSnapshotInput | None = None,
) -> IndexSnapshotResult:
    """Starts an asynchronous container indexing job for the active or specified snapshot."""
    return await ctx.assets.start_index_job(workspace_id, body)


@router.get("/containers")
async def list_containers(
    workspace_id: str,
    params: Annotated[ContainerListInput, Query()],
    ctx: AppCtxDep,
) -> PaginatedResult[ContainerRecord]:
    """Lists indexed containers in a snapshot with offset/limit pagination."""
    return await ctx.assets.list_containers(workspace_id, params)


@router.get("/objects")
async def list_objects(
    workspace_id: str,
    params: Annotated[AssetObjectListInput, Query()],
    ctx: AppCtxDep,
) -> PaginatedResult[AssetObjectRecord]:
    """Lists native objects in a snapshot with optional filters and pagination."""
    return await ctx.assets.list_objects(workspace_id, params)


@router.get("/objects/classes")
async def list_object_classes(
    workspace_id: str,
    params: Annotated[ObjectClassListInput, Query()],
    ctx: AppCtxDep,
) -> list[ObjectClassSummary]:
    """Lists distinct native object classes and counts within a snapshot or container."""
    return await ctx.assets.list_object_classes(workspace_id, params)


@router.get("/objects/{object_id}/dependencies")
async def get_object_dependencies(
    workspace_id: str,
    object_id: int,
    ctx: AppCtxDep,
    snapshot_id: str | None = None,
) -> ObjectDependenciesResult:
    """Returns outgoing and incoming dependency edges for an object within a snapshot."""
    return await ctx.assets.get_object_dependencies(workspace_id, object_id, snapshot_id=snapshot_id)


@router.get("/assets")
async def list_logical_assets(
    workspace_id: str,
    params: Annotated[LogicalAssetListInput, Query()],
    ctx: AppCtxDep,
) -> PaginatedResult[LogicalAssetRecord]:
    """Lists or searches snapshot logical assets with offset/limit pagination."""
    return await ctx.assets.list_logical_assets(workspace_id, params)


@router.get("/assets/{asset_id}")
async def get_logical_asset(
    workspace_id: str,
    asset_id: int,
    ctx: AppCtxDep,
) -> LogicalAssetDetail:
    """Gets full metadata and member objects for a single logical asset."""
    return await ctx.assets.get_logical_asset(workspace_id, asset_id)


@router.get(
    "/assets/{asset_id}/preview",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def preview_logical_asset(
    workspace_id: str,
    asset_id: int,
    ctx: AppCtxDep,
) -> Response:
    """Renders and returns an in-memory binary media preview for a logical asset."""
    payload = await ctx.assets.render_preview(workspace_id, asset_id)
    encoded_name = quote(payload.filename, safe="")
    return Response(
        content=payload.data,
        media_type=payload.media_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{encoded_name}"},
    )


@router.post("/exports", status_code=202)
async def start_export_job(
    workspace_id: str,
    body: ExportAssetsInput,
    ctx: AppCtxDep,
) -> ExportAssetsResult:
    """Submits an asynchronous batch export job for selected or filtered logical assets."""
    return await ctx.assets.start_export_job(workspace_id, body)
