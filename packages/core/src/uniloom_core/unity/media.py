# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""In-memory media preview rendering and single-load batch export extraction for Unity assets."""

from __future__ import annotations

import base64
import json
import threading
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import UnityPy
from PIL import Image

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.assets import AssetObjectRecord, LogicalAssetDetail
from uniloom_core.plugins.protocols import AssetExportOutcome, ExportItem, PreviewPayload
from uniloom_core.unity.parser import decode_text_bytes, infer_text_mime, load_unity_bytes, normalize_cab_name

_AUDIO_DECODE_LOCK = threading.Lock()
_AUDIO_MIME_BY_EXT: dict[str, str] = {
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
}
_PREVIEWABLE_UNITY_CLASSES = frozenset({"Texture2D", "Sprite", "AudioClip", "TextAsset"})


def _require_primary_object(asset: LogicalAssetDetail) -> AssetObjectRecord:
    for member in asset.members:
        if member.role == "primary":
            return member.object
    raise UniLoomError(
        ErrorCode.OBJECT_NOT_FOUND,
        f"Logical asset {asset.id} has no primary native object",
        details={"asset_id": asset.id},
    )


def index_unity_readers(env: UnityPy.Environment) -> dict[tuple[str, int], Any]:
    """Indexes UnityPy object readers by normalized `(cab_name, path_id)` keys."""
    readers: dict[tuple[str, int], Any] = {}
    for reader in env.objects:
        assets_file = reader.assets_file
        cab = normalize_cab_name(assets_file.name if assets_file is not None else None)
        readers.setdefault((cab, int(reader.path_id)), reader)
    return readers


def _serialize_typetree_json(data: Any) -> bytes:
    def _default(value: Any) -> Any:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return base64.b64encode(bytes(value)).decode("ascii")
        return str(value)

    text = json.dumps(data, indent=2, ensure_ascii=False, default=_default)
    return text.encode("utf-8", errors="replace")


def encode_png_image(image: Image.Image | None, asset_id: int) -> bytes:
    """Encodes a Pillow image to PNG bytes, rejecting empty or missing images."""
    if image is None or image.width <= 0 or image.height <= 0:
        raise UniLoomError(
            ErrorCode.PREVIEW_UNSUPPORTED,
            f"Image asset {asset_id} has empty dimensions",
            details={"asset_id": asset_id},
        )
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _extract_audio_samples(obj: Any, asset: LogicalAssetDetail) -> dict[str, bytes]:
    with _AUDIO_DECODE_LOCK:
        samples = obj.samples
    decoded = (
        {str(k): bytes(v) for k, v in samples.items() if isinstance(k, str) and isinstance(v, (bytes, bytearray))}
        if samples
        else {}
    )
    if not decoded:
        raise UniLoomError(
            ErrorCode.PREVIEW_UNSUPPORTED,
            f"AudioClip '{asset.name}' contains no decodable audio samples",
            details={"asset_id": asset.id},
        )
    return decoded


def _ensure_filename_extension(name: str, ext: str) -> str:
    if ext and not name.lower().endswith(ext.lower()):
        return f"{name}{ext}"
    return name


def decode_unity_media_items(
    reader: Any,
    primary: AssetObjectRecord,
    asset: LogicalAssetDetail,
) -> list[tuple[str, str, bytes]]:
    """Decodes an object into `(filename, media_type, payload_bytes)` tuples."""
    cls = primary.class_name
    if cls in {"Texture2D", "Sprite"}:
        return [(f"{asset.name}.png", "image/png", encode_png_image(reader.read().image, asset.id))]

    if cls == "AudioClip":
        samples = _extract_audio_samples(reader.read(), asset)
        return [
            (
                sample_name,
                _AUDIO_MIME_BY_EXT.get(Path(sample_name).suffix.lower(), "application/octet-stream"),
                sample_bytes,
            )
            for sample_name, sample_bytes in samples.items()
        ]

    if cls == "TextAsset":
        raw_bytes = decode_text_bytes(reader.read().m_Script)
        ext_hint = Path(primary.container_path or "").suffix.lower()
        mime, ext, _ = infer_text_mime(raw_bytes, ext_hint)
        filename = _ensure_filename_extension(asset.name, ext)
        return [(filename, mime, raw_bytes)]

    if cls == "Mesh":
        return [(f"{asset.name}.obj", "text/plain; charset=utf-8", reader.read().export().encode("utf-8"))]

    tree = reader.read_typetree()
    return [(f"{asset.name}.json", "application/json", _serialize_typetree_json(tree))]


def render_unity_preview(vpath: str, data: bytes, asset: LogicalAssetDetail) -> PreviewPayload:
    """Renders an in-memory media preview for a supported Unity or raw file logical asset."""
    primary = _require_primary_object(asset)
    if primary.class_name == "RawFile":
        mime, ext, _ = infer_text_mime(data, Path(vpath).suffix.lower())
        filename = _ensure_filename_extension(primary.name, ext)
        return PreviewPayload(data=data, media_type=mime, filename=filename)

    if primary.class_name not in _PREVIEWABLE_UNITY_CLASSES:
        raise UniLoomError(
            ErrorCode.PREVIEW_UNSUPPORTED,
            f"Preview is not supported for object class '{primary.class_name}'",
            details={"asset_id": asset.id, "class_name": primary.class_name},
        )

    env = load_unity_bytes(data)
    readers = index_unity_readers(env)
    reader = readers.get((primary.cab_name, primary.path_id))
    if reader is None:
        raise UniLoomError(
            ErrorCode.OBJECT_NOT_FOUND,
            f"Object ({primary.cab_name}, {primary.path_id}) not found in container '{vpath}'",
            details={"cab_name": primary.cab_name, "path_id": primary.path_id},
        )

    filename, media_type, payload = decode_unity_media_items(reader, primary, asset)[0]
    return PreviewPayload(data=payload, media_type=media_type, filename=filename)


def extract_unity_export_batch(
    vpath: str,
    data: bytes,
    assets: list[LogicalAssetDetail],
    *,
    custom_extractor: Callable[
        [dict[tuple[str, int], Any], LogicalAssetDetail, AssetObjectRecord], list[ExportItem] | None
    ]
    | None = None,
) -> list[AssetExportOutcome]:
    """Loads the container once and extracts decoded export items for every requested asset."""
    outcomes: list[AssetExportOutcome] = []
    unity_assets: list[tuple[LogicalAssetDetail, AssetObjectRecord]] = []

    for asset in assets:
        try:
            primary = _require_primary_object(asset)
        except Exception as exc:
            outcomes.append(AssetExportOutcome(asset_id=asset.id, error=f"{type(exc).__name__}: {exc}"))
            continue
        if primary.class_name == "RawFile":
            outcomes.append(
                AssetExportOutcome(
                    asset_id=asset.id,
                    items=[
                        ExportItem(
                            relative_dir=asset.asset_type.value,
                            filename=primary.name or Path(vpath).name,
                            data=data,
                        )
                    ],
                )
            )
        else:
            unity_assets.append((asset, primary))

    if not unity_assets:
        return outcomes

    env = load_unity_bytes(data)
    readers = index_unity_readers(env)

    for asset, primary in unity_assets:
        try:
            if custom_extractor is not None:
                custom_items = custom_extractor(readers, asset, primary)
                if custom_items is not None:
                    outcomes.append(AssetExportOutcome(asset_id=asset.id, items=custom_items))
                    continue

            reader = readers.get((primary.cab_name, primary.path_id))
            if reader is None:
                outcomes.append(
                    AssetExportOutcome(
                        asset_id=asset.id,
                        error=f"Object ({primary.cab_name}, {primary.path_id}) not found in container '{vpath}'",
                    )
                )
                continue
            decoded = decode_unity_media_items(reader, primary, asset)
            outcomes.append(
                AssetExportOutcome(
                    asset_id=asset.id,
                    items=[
                        ExportItem(relative_dir=asset.asset_type.value, filename=fname, data=payload)
                        for fname, _, payload in decoded
                    ],
                )
            )
        except Exception as exc:
            outcomes.append(AssetExportOutcome(asset_id=asset.id, error=f"{type(exc).__name__}: {exc}"))

    return outcomes
