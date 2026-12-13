# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Single-object 1:1 logical asset assembler for standard Unity containers."""

from __future__ import annotations

from uniloom_core.models.assets import (
    AssetObjectRecord,
    ContainerRecord,
    LogicalAssetType,
)
from uniloom_core.plugins.protocols import AssembledLogicalAsset, AssembledMember

_SKIPPED_CLASSES = frozenset(
    {
        "AssetBundle",
        "MonoScript",
        "SpriteAtlas",
        "Transform",
        "RectTransform",
        "MeshFilter",
        "MeshRenderer",
        "SkinnedMeshRenderer",
        "BoxCollider",
        "SphereCollider",
        "CapsuleCollider",
        "MeshCollider",
        "PreloadData",
        "Shader",
    }
)


def _classify_object(obj: AssetObjectRecord) -> tuple[LogicalAssetType, bool, str | None]:
    cls = obj.class_name
    if cls in {"Texture2D", "Sprite"}:
        return LogicalAssetType.IMAGE, True, "image/png"
    if cls == "AudioClip":
        # Exact audio MIME (.wav/.ogg/.m4a) is determined after decoding the FMOD/stream payload.
        return LogicalAssetType.AUDIO, True, None
    if cls in {"TextAsset", "RawFile"}:
        is_utf8 = bool(obj.metadata.get("is_utf8", False))
        mime = str(
            obj.metadata.get("mime_type") or ("text/plain; charset=utf-8" if is_utf8 else "application/octet-stream")
        )
        return (LogicalAssetType.TEXT if is_utf8 else LogicalAssetType.BINARY), True, mime
    if cls == "Mesh":
        return LogicalAssetType.MESH, False, None
    if cls == "Material":
        return LogicalAssetType.MATERIAL, False, None
    if cls == "GameObject":
        return LogicalAssetType.PREFAB, False, None
    return LogicalAssetType.OTHER, False, None


def assemble_single_object_assets(
    vpath: str,
    container: ContainerRecord,
    objects: list[AssetObjectRecord],
) -> list[AssembledLogicalAsset]:
    """Maps each browsable native object in a container 1:1 into a logical asset."""
    assembled: list[AssembledLogicalAsset] = []
    for obj in objects:
        if obj.class_name in _SKIPPED_CLASSES:
            continue

        asset_type, previewable, preview_mime = _classify_object(obj)
        display_path = obj.container_path or f"{vpath}/{obj.name}"
        asset_key = f"obj:{vpath}:{obj.cab_name}:{obj.path_id}"
        metadata = dict(obj.metadata)
        metadata["class_name"] = obj.class_name
        metadata["container_type"] = container.container_type.value

        assembled.append(
            AssembledLogicalAsset(
                asset_key=asset_key,
                asset_type=asset_type,
                name=obj.name,
                display_path=display_path,
                source_vpath=vpath,
                preview_mime=preview_mime,
                previewable=previewable,
                metadata=metadata,
                members=[AssembledMember(object_id=obj.id, role="primary")],
            )
        )
    return assembled
