# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Pydantic v2 contracts for containers, asset objects, dependencies, logical assets, and exports."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ContainerType(StrEnum):
    """Detected physical container format."""

    UNITY_AB = "unity_ab"
    RAW_FILE = "raw_file"
    UNKNOWN = "unknown"


class ContainerStatus(StrEnum):
    """Parse outcome for a container record."""

    OK = "ok"
    FAILED = "failed"


class LogicalAssetType(StrEnum):
    """User-facing logical asset category."""

    IMAGE = "image"
    AUDIO = "audio"
    TEXT = "text"
    BINARY = "binary"
    MESH = "mesh"
    MATERIAL = "material"
    PREFAB = "prefab"
    OTHER = "other"


class ContainerRecord(BaseModel):
    """Indexed container record, optionally annotated with snapshot virtual file metadata."""

    id: int
    content_sha256: str
    plugin_id: str | None = None
    container_type: ContainerType
    status: ContainerStatus
    error_message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    indexed_at: datetime
    virtual_file_id: int | None = None
    vpath: str | None = None
    object_count: int = 0


class AssetObjectRecord(BaseModel):
    """Native object extracted from a parsed container."""

    id: int
    container_id: int
    cab_name: str
    path_id: int
    class_name: str
    name: str
    container_path: str | None = None
    byte_size: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_vpath: str | None = None


class ObjectDependencyEdge(BaseModel):
    """Directed technical dependency edge between two native objects within a snapshot."""

    source_object_id: int
    source_name: str | None = None
    source_class_name: str | None = None
    source_vpath: str | None = None
    target_cab_name: str
    target_path_id: int
    relation: str = "pptr"
    resolved_target_object_id: int | None = None
    target_name: str | None = None
    target_class_name: str | None = None
    target_vpath: str | None = None


class ObjectDependenciesResult(BaseModel):
    """Outgoing and incoming dependency edges for a single native object."""

    object: AssetObjectRecord
    outgoing: list[ObjectDependencyEdge] = Field(default_factory=list)
    incoming: list[ObjectDependencyEdge] = Field(default_factory=list)


class ObjectClassSummary(BaseModel):
    """Distinct native object class name and occurrence count within a snapshot or container."""

    class_name: str
    count: int


class LogicalAssetRecord(BaseModel):
    """Snapshot-scoped logical asset summary."""

    id: int
    snapshot_id: str
    plugin_id: str | None = None
    asset_key: str
    asset_type: LogicalAssetType
    name: str
    display_path: str
    source_vpath: str
    preview_mime: str | None = None
    previewable: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class LogicalAssetMemberRecord(BaseModel):
    """Member object participating in a logical asset."""

    role: str
    object: AssetObjectRecord


class LogicalAssetDetail(LogicalAssetRecord):
    """Full logical asset record including its member native objects."""

    members: list[LogicalAssetMemberRecord] = Field(default_factory=list)


class IndexSnapshotInput(BaseModel):
    """Input parameters for indexing containers and assets of a snapshot."""

    snapshot_id: str | None = None


class IndexSnapshotResult(BaseModel):
    """Confirmation payload returned when an asynchronous indexing job is submitted."""

    job_id: str
    workspace_id: str
    snapshot_id: str
    message: str


class ContainerListInput(BaseModel):
    """Input parameters for paginated container listing."""

    snapshot_id: str | None = None
    status: ContainerStatus | None = None
    container_type: ContainerType | None = None
    query: str = ""
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=1000)


class ObjectClassListInput(BaseModel):
    """Input parameters for listing distinct native object classes in a snapshot or container."""

    snapshot_id: str | None = None
    container_id: int | None = None


class AssetObjectListInput(BaseModel):
    """Input parameters for paginated native object listing."""

    snapshot_id: str | None = None
    container_id: int | None = None
    class_name: str | None = None
    query: str = ""
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=1000)


class LogicalAssetListInput(BaseModel):
    """Input parameters for paginated logical asset listing and search."""

    snapshot_id: str | None = None
    asset_type: LogicalAssetType | None = None
    query: str = ""
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=1000)


class ExportAssetsInput(BaseModel):
    """Input parameters for submitting an asynchronous batch asset export job."""

    output_dir: str
    snapshot_id: str | None = None
    asset_ids: list[int] | None = None
    asset_type: LogicalAssetType | None = None
    query: str = ""


class ExportAssetsResult(BaseModel):
    """Confirmation payload returned when a batch export job is submitted."""

    job_id: str
    workspace_id: str
    snapshot_id: str
    output_dir: str
    message: str
