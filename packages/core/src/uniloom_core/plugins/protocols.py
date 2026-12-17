# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Stateless protocol definitions and transfer payloads for UniLoom game adapter plugins."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from uniloom_core.models.assets import (
    AssetObjectRecord,
    ContainerRecord,
    ContainerStatus,
    ContainerType,
    LogicalAssetDetail,
    LogicalAssetType,
)
from uniloom_core.models.plugins import ProbeResult


@dataclass(slots=True)
class ParsedObjectData:
    """Native object metadata extracted from a container."""

    cab_name: str
    path_id: int
    class_name: str
    name: str
    container_path: str | None = None
    byte_size: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ParsedDependencyData:
    """Raw technical reference edge extracted from a container object."""

    source_cab_name: str
    source_path_id: int
    target_cab_name: str
    target_path_id: int
    relation: str = "pptr"


@dataclass(slots=True)
class ParsedContainerResult:
    """Outcome of parsing a single physical container file."""

    container_type: ContainerType
    status: ContainerStatus
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    objects: list[ParsedObjectData] = field(default_factory=list)
    dependencies: list[ParsedDependencyData] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class AssembledMember:
    """Member link between a logical asset and a persisted native object."""

    object_id: int
    role: str = "primary"


@dataclass(slots=True)
class AssembledLogicalAsset:
    """Logical asset produced by a plugin for a snapshot.

    `metadata` stores plugin-specific delta/override fields; on read, storage hydrates
    and merges the primary native object's metadata (`class_name`, `container_type`, etc.)
    underneath `metadata`.
    """

    asset_key: str
    asset_type: LogicalAssetType
    name: str
    display_path: str
    source_vpath: str
    preview_mime: str | None = None
    previewable: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    members: list[AssembledMember] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PreviewPayload:
    """In-memory media payload returned for HTTP or adapter preview responses."""

    data: bytes
    media_type: str
    filename: str


@dataclass(frozen=True, slots=True)
class ExportItem:
    """Single decoded output item returned by a plugin for safe disk writing."""

    relative_dir: str
    filename: str
    data: bytes


@dataclass(frozen=True, slots=True)
class AssetExportOutcome:
    """Per-asset extraction result produced when exporting a batch from one container."""

    asset_id: int
    items: list[ExportItem] = field(default_factory=list)
    error: str | None = None


class AssetPipelineHandler(Protocol):
    """Stateless container parsing, logical assembly, preview, and export hooks."""

    def transform_stream(self, vpath: str, raw_bytes: bytes) -> bytes:
        """Transforms raw container bytes before parsing, e.g. decryption or stream decompression."""
        ...

    def parse_container(self, vpath: str, data: bytes) -> ParsedContainerResult:
        """Parses a container byte payload into native objects and dependency edges."""
        ...

    def assemble_logical_assets(
        self,
        vpath: str,
        container: ContainerRecord,
        objects: list[AssetObjectRecord],
    ) -> list[AssembledLogicalAsset]:
        """Assembles user-facing logical assets from parsed container objects."""
        ...

    def render_preview(self, vpath: str, data: bytes, asset: LogicalAssetDetail) -> PreviewPayload:
        """Renders an in-memory media preview for a logical asset."""
        ...

    def extract_export_batch(
        self,
        vpath: str,
        data: bytes,
        assets: list[LogicalAssetDetail],
    ) -> list[AssetExportOutcome]:
        """Extracts decoded export files for a batch of logical assets from one container."""
        ...


class GamePlugin(AssetPipelineHandler, Protocol):
    """Stateless pipeline extension interface implemented by game adapter plugins."""

    plugin_id: str
    display_name: str
    version: str

    def probe(self, workspace_root: Path, mount_roots: list[Path]) -> ProbeResult:
        """Evaluates whether this plugin matches the given workspace and mount directories."""
        ...
