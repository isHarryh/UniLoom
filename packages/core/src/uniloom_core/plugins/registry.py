# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Entry-point discovery and runtime registry for UniLoom plugins."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
from typing import cast

from loguru import logger

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.plugins import PluginInfo, ProbeResult
from uniloom_core.plugins.protocols import AssetPipelineHandler, GamePlugin

PLUGIN_ENTRY_POINT_GROUP = "uniloom.plugins"


class PluginRegistry:
    """Manages discovered and registered stateless `GamePlugin` instances."""

    def __init__(self) -> None:
        self._plugins: dict[str, GamePlugin] = {}
        self._default_handler: AssetPipelineHandler | None = None

    def discover(self, group: str = PLUGIN_ENTRY_POINT_GROUP) -> list[PluginInfo]:
        """Discovers and loads installed plugins registered under the given entry-point group."""
        discovered: list[PluginInfo] = []
        for ep in metadata.entry_points(group=group):
            try:
                factory = ep.load()
                loaded = factory() if callable(factory) else factory
                plugin = cast(GamePlugin, loaded)
                self.register(plugin)
                discovered.append(self._to_info(plugin))
            except Exception as exc:
                logger.opt(exception=exc).error("Failed to load plugin entry point '{}'", ep.name)
        return discovered

    def register(self, plugin: GamePlugin) -> None:
        """Registers a plugin instance by its `plugin_id`."""
        self._plugins[plugin.plugin_id] = plugin
        logger.debug("Registered plugin '{}' ({} v{})", plugin.plugin_id, plugin.display_name, plugin.version)

    def get(self, plugin_id: str) -> GamePlugin:
        """Returns a registered plugin or raises `PLUGIN_NOT_FOUND`."""
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise UniLoomError(
                ErrorCode.PLUGIN_NOT_FOUND,
                f"Plugin not found: {plugin_id}",
                details={"plugin_id": plugin_id, "available_plugins": sorted(self._plugins)},
            )
        return plugin

    def resolve_handler(self, plugin_id: str | None) -> AssetPipelineHandler:
        """Returns the registered game plugin for `plugin_id`, or the built-in default Unity handler when `None`."""
        if plugin_id is not None:
            return self.get(plugin_id)
        if self._default_handler is None:
            from uniloom_core.unity.handler import DefaultUnityHandler

            self._default_handler = DefaultUnityHandler()
        return self._default_handler

    def list_plugins(self) -> list[PluginInfo]:
        """Lists metadata for all registered plugins sorted by `plugin_id`."""
        return [self._to_info(self._plugins[pid]) for pid in sorted(self._plugins)]

    def probe_all(self, workspace_root: Path, mount_roots: list[Path]) -> list[ProbeResult]:
        """Runs `probe()` across all registered plugins ordered by match, score desc, then ID asc."""
        results: list[ProbeResult] = []
        for plugin in self._plugins.values():
            try:
                results.append(plugin.probe(workspace_root, mount_roots))
            except Exception as exc:
                logger.opt(exception=exc).warning("Plugin '{}' probe failed", plugin.plugin_id)
                results.append(
                    ProbeResult(
                        plugin_id=plugin.plugin_id,
                        matched=False,
                        score=0.0,
                        reason=f"Probe error: {exc}",
                    )
                )
        return sorted(results, key=lambda item: (not item.matched, -item.score, item.plugin_id))

    @staticmethod
    def _to_info(plugin: GamePlugin) -> PluginInfo:
        return PluginInfo(
            plugin_id=plugin.plugin_id,
            display_name=plugin.display_name,
            version=plugin.version,
        )
