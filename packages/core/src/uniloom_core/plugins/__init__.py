# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Plugin protocol contracts and entry-point discovery registry."""

from uniloom_core.plugins.protocols import (
    AssembledLogicalAsset,
    AssembledMember,
    AssetExportOutcome,
    AssetPipelineHandler,
    ExportItem,
    GamePlugin,
    ParsedContainerResult,
    ParsedDependencyData,
    ParsedObjectData,
    PreviewPayload,
)
from uniloom_core.plugins.registry import PLUGIN_ENTRY_POINT_GROUP, PluginRegistry

__all__ = [
    "PLUGIN_ENTRY_POINT_GROUP",
    "AssembledLogicalAsset",
    "AssembledMember",
    "AssetExportOutcome",
    "AssetPipelineHandler",
    "ExportItem",
    "GamePlugin",
    "ParsedContainerResult",
    "ParsedDependencyData",
    "ParsedObjectData",
    "PluginRegistry",
    "PreviewPayload",
]
