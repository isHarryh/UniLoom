# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Official Arknights game adapter plugin entry point and directory probing."""

from __future__ import annotations

import json
import os
from pathlib import Path

from uniloom_core.models.assets import AssetObjectRecord, ContainerRecord, LogicalAssetDetail
from uniloom_core.models.plugins import ProbeResult
from uniloom_core.plugins.protocols import AssembledLogicalAsset, AssetExportOutcome, PreviewPayload
from uniloom_core.unity.handler import DefaultUnityHandler

from uniloom_plugin_arknights.lz4ak import normalize_unityfs_lz4ak
from uniloom_plugin_arknights.rgba import (
    assemble_arknights_assets,
    extract_arknights_export_batch,
    render_arknights_preview,
)

_MANIFEST_FILENAME = "hot_update_list.json"


def _read_manifest_version(manifest_path: Path) -> str | None:
    try:
        if not manifest_path.is_file():
            return None
        with manifest_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    ab_infos = data.get("abInfos")
    version_id = data.get("versionId")
    if isinstance(ab_infos, list) and isinstance(version_id, str) and version_id.strip():
        return version_id.strip()
    return None


def _has_shallow_ab_files(root: Path) -> bool:
    subdirs: list[Path] = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if entry.is_file() and entry.name.lower().endswith(".ab"):
                        return True
                    if entry.is_dir() and not entry.name.startswith("."):
                        subdirs.append(Path(entry.path))
                except OSError:
                    continue
    except OSError:
        return False

    for subdir in subdirs:
        try:
            with os.scandir(subdir) as children:
                for child in children:
                    try:
                        if child.is_file() and child.name.lower().endswith(".ab"):
                            return True
                    except OSError:
                        continue
        except OSError:
            continue
    return False


class ArknightsPlugin(DefaultUnityHandler):
    """Official Arknights adapter supporting LZ4AK bundles and RGB-A texture assembly."""

    plugin_id: str = "arknights"
    display_name: str = "Arknights"
    version: str = "1.0.0"

    def probe(self, workspace_root: Path, mount_roots: list[Path]) -> ProbeResult:
        """Detects Arknights resource mounts containing `hot_update_list.json` and `.ab` bundles."""
        version_id = next(
            (
                v
                for mount_root in mount_roots
                if (v := _read_manifest_version(mount_root / _MANIFEST_FILENAME)) is not None
            ),
            None,
        )
        if version_id is None:
            return ProbeResult(
                plugin_id=self.plugin_id,
                matched=False,
                score=0.0,
                reason="No Arknights hot_update_list.json found in mounted directories",
            )

        if any(_has_shallow_ab_files(mount_root) for mount_root in mount_roots):
            return ProbeResult(
                plugin_id=self.plugin_id,
                matched=True,
                score=0.95,
                reason=f"Detected Arknights hot_update_list.json (version {version_id}) and .ab bundles",
            )
        return ProbeResult(
            plugin_id=self.plugin_id,
            matched=True,
            score=0.80,
            reason=f"Detected Arknights hot_update_list.json (version {version_id})",
        )

    def transform_stream(self, vpath: str, raw_bytes: bytes) -> bytes:
        """Rewrites LZ4AK UnityFS containers into standard LZ4 UnityFS streams."""
        return normalize_unityfs_lz4ak(raw_bytes)

    def assemble_logical_assets(
        self,
        vpath: str,
        container: ContainerRecord,
        objects: list[AssetObjectRecord],
    ) -> list[AssembledLogicalAsset]:
        """Assembles logical assets with Material-first RGB-A pairing and Sprite alpha propagation."""
        return assemble_arknights_assets(vpath, container, objects)

    def render_preview(self, vpath: str, data: bytes, asset: LogicalAssetDetail) -> PreviewPayload:
        """Renders RGB-A merged previews when an alpha member is present, otherwise uses default rendering."""
        return render_arknights_preview(vpath, data, asset)

    def extract_export_batch(
        self,
        vpath: str,
        data: bytes,
        assets: list[LogicalAssetDetail],
    ) -> list[AssetExportOutcome]:
        """Extracts batch export items in a single container load with RGB-A merging support."""
        return extract_arknights_export_batch(vpath, data, assets)
