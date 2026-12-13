# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Application service for VFS listing, lazy tree expansion, and search."""

from __future__ import annotations

from uniloom_core.context import WorkspaceRegistry
from uniloom_core.models.vfs import (
    PaginatedResult,
    VfsListInput,
    VfsNodeItem,
    VfsSearchInput,
    VfsTreeNode,
)
from uniloom_core.paths import normalize_vfs_path


class VfsService:
    """Serves virtual filesystem browsing, lazy tree loading, and search queries."""

    def __init__(self, registry: WorkspaceRegistry) -> None:
        self._registry = registry

    async def list_entries(self, workspace_id: str, data: VfsListInput) -> PaginatedResult[VfsNodeItem]:
        """Lists direct children under a VFS path with offset/limit pagination."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)
        parent_path = normalize_vfs_path(data.path)

        items, total = await handle.db.list_vfs_entries(
            snapshot_id=snapshot_id,
            parent_path=parent_path,
            offset=data.offset,
            limit=data.limit,
        )
        return PaginatedResult.from_page(items, total=total, offset=data.offset, limit=data.limit)

    async def get_tree(
        self,
        workspace_id: str,
        *,
        path: str = "",
        snapshot_id: str | None = None,
    ) -> list[VfsTreeNode]:
        """Returns a single layer of subdirectory nodes for lazy tree expansion."""
        handle = self._registry.require(workspace_id)
        resolved_snap = await handle.resolve_snapshot_id(snapshot_id)
        parent_path = normalize_vfs_path(path)
        return await handle.db.get_vfs_tree(snapshot_id=resolved_snap, parent_path=parent_path)

    async def search_entries(self, workspace_id: str, data: VfsSearchInput) -> PaginatedResult[VfsNodeItem]:
        """Searches VFS entries by name or path with offset/limit pagination."""
        handle = self._registry.require(workspace_id)
        snapshot_id = await handle.resolve_snapshot_id(data.snapshot_id)

        items, total = await handle.db.search_vfs_entries(
            snapshot_id=snapshot_id,
            query=data.query,
            field=data.field,
            offset=data.offset,
            limit=data.limit,
        )
        return PaginatedResult.from_page(items, total=total, offset=data.offset, limit=data.limit)
