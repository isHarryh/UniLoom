# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Application service for plugin discovery, workspace probing, and plugin binding."""

from __future__ import annotations

import asyncio

from uniloom_core.context import WorkspaceRegistry
from uniloom_core.models.plugins import PluginInfo, ProbeResult, SetWorkspacePluginInput
from uniloom_core.models.workspace import WorkspaceSummary
from uniloom_core.pipeline.jobs import JobManager
from uniloom_core.plugins.registry import PluginRegistry


class PluginService:
    """Manages plugin listing, probing, and workspace plugin binding."""

    def __init__(
        self,
        registry: WorkspaceRegistry,
        plugins: PluginRegistry,
        job_manager: JobManager,
    ) -> None:
        self._registry = registry
        self._plugins = plugins
        self._job_manager = job_manager

    def list_plugins(self) -> list[PluginInfo]:
        """Lists all discovered and registered plugins."""
        return self._plugins.list_plugins()

    async def probe_workspace(self, workspace_id: str) -> list[ProbeResult]:
        """Probes an open workspace's mounted directories across all registered plugins."""
        handle = self._registry.require(workspace_id)
        return await asyncio.to_thread(
            lambda: self._plugins.probe_all(handle.store.workspace_dir, list(handle.store.get_mount_roots().values()))
        )

    async def set_workspace_plugin(self, workspace_id: str, data: SetWorkspacePluginInput) -> WorkspaceSummary:
        """Binds an open workspace to a registered plugin ID, or unbinds it when `plugin_id` is `None`."""
        async with self._registry.lock_workspace(workspace_id) as handle:
            if data.plugin_id is not None:
                self._plugins.get(data.plugin_id)
            self._job_manager.reject_if_active(
                handle.job_key_prefix,
                action=f"switch plugin for workspace '{workspace_id}'",
            )
            await asyncio.to_thread(handle.store.set_plugin_id, data.plugin_id)
            return await handle.to_summary()
