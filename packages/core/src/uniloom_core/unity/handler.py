# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Stateless built-in Unity AssetBundle pipeline handler and reusable base implementation."""

from __future__ import annotations

from uniloom_core.models.assets import (
    AssetObjectRecord,
    ContainerRecord,
    LogicalAssetDetail,
)
from uniloom_core.plugins.protocols import (
    AssembledLogicalAsset,
    AssetExportOutcome,
    ParsedContainerResult,
    PreviewPayload,
)
from uniloom_core.unity.assembler import assemble_single_object_assets
from uniloom_core.unity.media import extract_unity_export_batch, render_unity_preview
from uniloom_core.unity.parser import parse_unity_or_raw_container


class DefaultUnityHandler:
    """Built-in stateless handler for standard unencrypted Unity AssetBundles and raw files.

    External Unity game plugins may subclass this handler or reuse the functions in
    `uniloom_core.unity` directly, overriding only game-specific pipeline hooks.
    """

    def transform_stream(self, vpath: str, raw_bytes: bytes) -> bytes:
        """Returns container bytes unchanged for standard unencrypted Unity bundles."""
        return raw_bytes

    def parse_container(self, vpath: str, data: bytes) -> ParsedContainerResult:
        """Parses a standard Unity AssetBundle or falls back to a raw file container."""
        return parse_unity_or_raw_container(vpath, data)

    def assemble_logical_assets(
        self,
        vpath: str,
        container: ContainerRecord,
        objects: list[AssetObjectRecord],
    ) -> list[AssembledLogicalAsset]:
        """Assembles browsable native objects 1:1 into logical assets."""
        return assemble_single_object_assets(vpath, container, objects)

    def render_preview(self, vpath: str, data: bytes, asset: LogicalAssetDetail) -> PreviewPayload:
        """Renders an in-memory media preview payload for the requested asset."""
        return render_unity_preview(vpath, data, asset)

    def extract_export_batch(
        self,
        vpath: str,
        data: bytes,
        assets: list[LogicalAssetDetail],
    ) -> list[AssetExportOutcome]:
        """Loads a container once and extracts decoded export items for a batch of assets."""
        return extract_unity_export_batch(vpath, data, assets)
