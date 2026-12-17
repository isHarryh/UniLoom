# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""RGB-A texture pairing, multi-member logical asset assembly, preview, and batch export."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from PIL import Image
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.assets import AssetObjectRecord, ContainerRecord, LogicalAssetDetail
from uniloom_core.plugins.protocols import (
    AssembledLogicalAsset,
    AssembledMember,
    AssetExportOutcome,
    ExportItem,
    PreviewPayload,
)
from uniloom_core.unity.assembler import assemble_single_object_assets
from uniloom_core.unity.media import (
    encode_png_image,
    extract_unity_export_batch,
    index_unity_readers,
    render_unity_preview,
)
from uniloom_core.unity.parser import load_unity_bytes
from UnityPy.enums import ClassIDType, TextureFormat
from UnityPy.export import SpriteHelper, Texture2DConverter

_ALPHA_SUFFIX_RE = re.compile(r"^(.+?)(?:\[alpha\]|_alpha)$", re.IGNORECASE)
_BLEED_MASK_LUT_0 = [0 if a > 0 else 255 for a in range(256)]


def _parse_object_ref(raw: Any) -> tuple[str, int] | None:
    if not isinstance(raw, dict):
        return None
    cab_name = raw.get("cab_name")
    path_id = raw.get("path_id")
    if not isinstance(cab_name, str) or isinstance(path_id, bool) or not isinstance(path_id, int):
        return None
    if not cab_name or path_id == 0:
        return None
    return (cab_name, path_id)


def _dimension_fit_rank(rgb: AssetObjectRecord, alpha: AssetObjectRecord) -> int:
    rw = rgb.metadata.get("width")
    rh = rgb.metadata.get("height")
    aw = alpha.metadata.get("width")
    ah = alpha.metadata.get("height")
    if (
        isinstance(rw, int)
        and isinstance(rh, int)
        and isinstance(aw, int)
        and isinstance(ah, int)
        and rw > 0
        and rh > 0
        and aw > 0
        and ah > 0
    ):
        if rw == aw and rh == ah:
            return 0
        if rw * ah == rh * aw:
            return 1
    return 2


def resolve_alpha_pairs(objects: list[AssetObjectRecord]) -> dict[tuple[str, int], AssetObjectRecord]:
    """Maps RGB `Texture2D` `(cab_name, path_id)` keys to paired Alpha `Texture2D` records.

    Pairs via intra-container `Material` `_MainTex`/`_AlphaTex` slots first, then falls back
    to explicit `[alpha]` and `_alpha` naming suffixes for remaining unpaired textures.
    """
    textures_by_key: dict[tuple[str, int], AssetObjectRecord] = {
        (obj.cab_name, obj.path_id): obj for obj in objects if obj.class_name == "Texture2D"
    }
    if len(textures_by_key) < 2:
        return {}

    pairs: dict[tuple[str, int], AssetObjectRecord] = {}
    used_alpha_keys: set[tuple[str, int]] = set()

    for obj in objects:
        if obj.class_name != "Material":
            continue
        tex_envs = obj.metadata.get("tex_envs")
        if not isinstance(tex_envs, dict):
            continue
        main_ref = _parse_object_ref(tex_envs.get("_MainTex"))
        alpha_ref = _parse_object_ref(tex_envs.get("_AlphaTex"))
        if main_ref is None or alpha_ref is None or main_ref == alpha_ref:
            continue
        if main_ref not in textures_by_key or alpha_ref not in textures_by_key:
            continue
        if main_ref in pairs or main_ref in used_alpha_keys or alpha_ref in pairs or alpha_ref in used_alpha_keys:
            continue
        pairs[main_ref] = textures_by_key[alpha_ref]
        used_alpha_keys.add(alpha_ref)

    alpha_candidates: list[tuple[str, AssetObjectRecord]] = []
    rgb_by_base: dict[str, list[AssetObjectRecord]] = defaultdict(list)

    for key, tex in sorted(textures_by_key.items()):
        if key in pairs or key in used_alpha_keys:
            continue
        match = _ALPHA_SUFFIX_RE.fullmatch(tex.name)
        if match is not None:
            alpha_candidates.append((match.group(1).lower(), tex))
        else:
            rgb_by_base[tex.name.lower()].append(tex)

    for base_name, alpha_obj in alpha_candidates:
        candidates = [rgb for rgb in rgb_by_base.get(base_name, ()) if (rgb.cab_name, rgb.path_id) not in pairs]
        if not candidates:
            continue
        best_rgb = min(
            candidates,
            key=lambda rgb: (
                0 if rgb.cab_name == alpha_obj.cab_name else 1,
                _dimension_fit_rank(rgb, alpha_obj),
                rgb.cab_name,
                rgb.path_id,
            ),
        )
        pairs[(best_rgb.cab_name, best_rgb.path_id)] = alpha_obj
        used_alpha_keys.add((alpha_obj.cab_name, alpha_obj.path_id))

    return pairs


def assemble_arknights_assets(
    vpath: str,
    container: ContainerRecord,
    objects: list[AssetObjectRecord],
) -> list[AssembledLogicalAsset]:
    """Assembles logical assets folding paired Alpha textures and propagating alpha to Sprites."""
    alpha_by_rgb_key = resolve_alpha_pairs(objects)
    base_assets = assemble_single_object_assets(vpath, container, objects)
    if not alpha_by_rgb_key:
        return base_assets

    consumed_alpha_ids = {alpha_obj.id for alpha_obj in alpha_by_rgb_key.values()}
    objects_by_id = {obj.id: obj for obj in objects}
    assembled: list[AssembledLogicalAsset] = []

    for asset in base_assets:
        primary_obj = objects_by_id[asset.members[0].object_id]
        if primary_obj.id in consumed_alpha_ids:
            continue

        alpha_obj: AssetObjectRecord | None = None
        if primary_obj.class_name == "Texture2D":
            alpha_obj = alpha_by_rgb_key.get((primary_obj.cab_name, primary_obj.path_id))
        elif primary_obj.class_name == "Sprite":
            native_alpha = _parse_object_ref(primary_obj.metadata.get("alpha_texture"))
            tex_ref = _parse_object_ref(primary_obj.metadata.get("texture"))
            if native_alpha is None and tex_ref is not None:
                alpha_obj = alpha_by_rgb_key.get(tex_ref)

        if alpha_obj is not None:
            asset.members.append(AssembledMember(object_id=alpha_obj.id, role="alpha"))
            asset.metadata["alpha_merged"] = True
            asset.metadata["alpha_object_name"] = alpha_obj.name

        assembled.append(asset)

    return assembled


def _extract_alpha_channel(alpha_img: Image.Image, texture_format: TextureFormat | int | None = None) -> Image.Image:
    if texture_format == TextureFormat.Alpha8:
        return alpha_img.convert("RGBA").getchannel("A")
    if alpha_img.mode == "L":
        return alpha_img
    if alpha_img.mode in {"RGB", "RGBA"}:
        return alpha_img.getchannel("R")
    return alpha_img.convert("L")


def combine_rgb_with_alpha(
    rgb_img: Image.Image,
    alpha_img: Image.Image,
    *,
    alpha_texture_format: TextureFormat | int | None = None,
) -> Image.Image:
    """Merges an RGB image with an Alpha mask, bilinearly resizing alpha and removing edge bleeding."""
    if rgb_img.width <= 0 or rgb_img.height <= 0 or alpha_img.width <= 0 or alpha_img.height <= 0:
        raise UniLoomError(
            ErrorCode.PREVIEW_UNSUPPORTED,
            "Cannot merge RGB-A image with empty dimensions",
        )
    rgba = rgb_img.convert("RGBA")
    alpha_l = _extract_alpha_channel(alpha_img, alpha_texture_format)
    if alpha_l.size != rgba.size:
        alpha_l = alpha_l.resize(rgba.size, resample=Image.Resampling.BILINEAR)
    rgba.putalpha(alpha_l)
    rgba.paste((0, 0, 0, 0), mask=alpha_l.point(_BLEED_MASK_LUT_0))
    return rgba


def _find_member_object(asset: LogicalAssetDetail, role: str) -> AssetObjectRecord | None:
    for member in asset.members:
        if member.role == role:
            return member.object
    return None


def _resolve_sprite_render_data(sprite: Any) -> Any:
    atlas = None
    if sprite.m_SpriteAtlas:
        atlas = sprite.m_SpriteAtlas.deref_parse_as_object()
    elif sprite.m_AtlasTags and sprite.assets_file is not None:
        for obj in sprite.assets_file.objects.values():
            if obj.type == ClassIDType.SpriteAtlas and obj.peek_name() == sprite.m_AtlasTags[0]:
                atlas = obj.parse_as_object()
                break
    if atlas is not None:
        return next(value for key, value in atlas.m_RenderDataMap if key == sprite.m_RenderDataKey)
    return sprite.m_RD


def _render_merged_image(
    readers: dict[tuple[str, int], Any],
    vpath: str,
    primary: AssetObjectRecord,
    alpha_obj: AssetObjectRecord,
    asset: LogicalAssetDetail,
) -> bytes:
    primary_reader = readers.get((primary.cab_name, primary.path_id))
    if primary_reader is None:
        raise UniLoomError(
            ErrorCode.OBJECT_NOT_FOUND,
            f"Object ({primary.cab_name}, {primary.path_id}) not found in container '{vpath}'",
            details={"cab_name": primary.cab_name, "path_id": primary.path_id},
        )
    alpha_reader = readers.get((alpha_obj.cab_name, alpha_obj.path_id))
    if alpha_reader is None:
        raise UniLoomError(
            ErrorCode.OBJECT_NOT_FOUND,
            f"Alpha object ({alpha_obj.cab_name}, {alpha_obj.path_id}) not found in container '{vpath}'",
            details={"cab_name": alpha_obj.cab_name, "path_id": alpha_obj.path_id},
        )

    alpha_tex = alpha_reader.read()
    alpha_fmt = alpha_tex.m_TextureFormat

    if primary.class_name == "Texture2D":
        rgb_img = primary_reader.read().image
        alpha_img = alpha_tex.image
        if rgb_img is None or alpha_img is None:
            raise UniLoomError(
                ErrorCode.PREVIEW_UNSUPPORTED,
                f"Image asset {asset.id} could not be decoded for RGB-A merge",
                details={"asset_id": asset.id},
            )
        merged = combine_rgb_with_alpha(rgb_img, alpha_img, alpha_texture_format=alpha_fmt)
        return encode_png_image(merged, asset.id)

    if primary.class_name == "Sprite":
        sprite = primary_reader.read()
        render_data = _resolve_sprite_render_data(sprite)
        tex_pptr = render_data.texture
        if tex_pptr is None or tex_pptr.path_id == 0 or sprite.assets_file is None:
            raise UniLoomError(
                ErrorCode.OBJECT_NOT_FOUND,
                f"Sprite '{asset.name}' has no resolvable primary texture for RGB-A merge",
                details={"asset_id": asset.id},
            )
        rgb_tex = tex_pptr.deref_parse_as_object()
        # SpriteHelper caches unflipped texture images and performs FLIP_TOP_BOTTOM after cropping.
        raw_rgb = Texture2DConverter.get_image_from_texture2d(rgb_tex, False)
        raw_alpha = Texture2DConverter.get_image_from_texture2d(alpha_tex, False)
        merged_unflipped = combine_rgb_with_alpha(raw_rgb, raw_alpha, alpha_texture_format=alpha_fmt)

        cache: dict[Any, Any] = sprite.assets_file._cache
        native_alpha_pptr = render_data.alphaTexture
        cache_key: Any = (tex_pptr.path_id, native_alpha_pptr.path_id) if native_alpha_pptr else tex_pptr.path_id
        had_prev = cache_key in cache
        prev_val = cache.get(cache_key)
        cache[cache_key] = merged_unflipped
        try:
            rendered = SpriteHelper.get_image_from_sprite(sprite)
        finally:
            if had_prev:
                cache[cache_key] = prev_val
            else:
                cache.pop(cache_key, None)
        return encode_png_image(rendered, asset.id)

    raise UniLoomError(
        ErrorCode.PREVIEW_UNSUPPORTED,
        f"RGB-A merge is not supported for object class '{primary.class_name}'",
        details={"asset_id": asset.id, "class_name": primary.class_name},
    )


def render_arknights_preview(vpath: str, data: bytes, asset: LogicalAssetDetail) -> PreviewPayload:
    """Renders an RGB-A merged PNG preview when an alpha member exists, otherwise delegates to core."""
    alpha_obj = _find_member_object(asset, "alpha")
    if alpha_obj is None:
        return render_unity_preview(vpath, data, asset)

    primary = _find_member_object(asset, "primary")
    if primary is None:
        raise UniLoomError(
            ErrorCode.OBJECT_NOT_FOUND,
            f"Logical asset {asset.id} has no primary native object",
            details={"asset_id": asset.id},
        )

    env = load_unity_bytes(data)
    readers = index_unity_readers(env)
    png_bytes = _render_merged_image(readers, vpath, primary, alpha_obj, asset)
    return PreviewPayload(data=png_bytes, media_type="image/png", filename=f"{asset.name}.png")


def extract_arknights_export_batch(
    vpath: str,
    data: bytes,
    assets: list[LogicalAssetDetail],
) -> list[AssetExportOutcome]:
    """Loads a container once and extracts decoded export items, merging RGB-A assets inline."""
    if not any(_find_member_object(asset, "alpha") is not None for asset in assets):
        return extract_unity_export_batch(vpath, data, assets)

    def _extract_merged(
        readers: dict[tuple[str, int], Any],
        asset: LogicalAssetDetail,
        primary: AssetObjectRecord,
    ) -> list[ExportItem] | None:
        alpha_obj = _find_member_object(asset, "alpha")
        if alpha_obj is None:
            return None
        png_bytes = _render_merged_image(readers, vpath, primary, alpha_obj, asset)
        return [ExportItem(relative_dir=asset.asset_type.value, filename=f"{asset.name}.png", data=png_bytes)]

    return extract_unity_export_batch(vpath, data, assets, custom_extractor=_extract_merged)
