# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for Arknights RGB-A pairing, channel merging, Sprite alpha support, and full pipeline integration."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
import UnityPy
from lz4ak_fixtures import repack_unityfs_as_lz4ak
from PIL import Image
from uniloom_core.context import AppContext
from uniloom_core.models import (
    AddMountInput,
    AssetObjectRecord,
    ContainerRecord,
    ContainerStatus,
    ContainerType,
    ExportAssetsInput,
    JobStatus,
    LogicalAssetListInput,
    LogicalAssetType,
    OpenWorkspaceInput,
    ScanWorkspaceInput,
    SetWorkspacePluginInput,
)
from uniloom_plugin_arknights.rgba import (
    assemble_arknights_assets,
    combine_rgb_with_alpha,
    resolve_alpha_pairs,
)
from UnityPy.enums import TextureFormat


def _make_obj(
    obj_id: int,
    *,
    class_name: str,
    name: str,
    path_id: int,
    cab_name: str = "cab-main",
    metadata: dict[str, Any] | None = None,
) -> AssetObjectRecord:
    return AssetObjectRecord(
        id=obj_id,
        container_id=1,
        cab_name=cab_name,
        path_id=path_id,
        class_name=class_name,
        name=name,
        container_path=None,
        byte_size=128,
        metadata=metadata or {},
    )


def _assert_top_transparent_bottom_green_png(png_bytes: bytes) -> None:
    with Image.open(BytesIO(png_bytes)) as img:
        assert img.size == (32, 32)
        assert img.getpixel((4, 2)) == (0, 0, 0, 0)
        px = img.getpixel((4, 28))
        assert isinstance(px, tuple)
        r, g, b, a = px
        assert a == 255
        assert g > 180
        assert r < 40
        assert b < 40


def test_resolve_alpha_pairs_material_first_and_explicit_naming_fallback() -> None:
    # Two identically named RGB/Alpha Texture2D pairs disambiguated strictly via Material _MainTex/_AlphaTex.
    objects = [
        _make_obj(
            1, class_name="Texture2D", name="char_002_amiya", path_id=101, metadata={"width": 512, "height": 512}
        ),
        _make_obj(
            2, class_name="Texture2D", name="char_002_amiya[alpha]", path_id=201, metadata={"width": 512, "height": 512}
        ),
        _make_obj(
            3, class_name="Texture2D", name="char_002_amiya", path_id=102, metadata={"width": 256, "height": 256}
        ),
        _make_obj(
            4, class_name="Texture2D", name="char_002_amiya[alpha]", path_id=202, metadata={"width": 256, "height": 256}
        ),
        _make_obj(
            5,
            class_name="Material",
            name="mat_back",
            path_id=301,
            metadata={
                "tex_envs": {
                    "_MainTex": {"cab_name": "cab-main", "path_id": 102},
                    "_AlphaTex": {"cab_name": "cab-main", "path_id": 202},
                }
            },
        ),
        _make_obj(
            6,
            class_name="Material",
            name="mat_front",
            path_id=302,
            metadata={
                "tex_envs": {
                    "_MainTex": {"cab_name": "cab-main", "path_id": 101},
                    "_AlphaTex": {"cab_name": "cab-main", "path_id": 201},
                }
            },
        ),
        # Unbound fallback pair using `_alpha` suffix.
        _make_obj(7, class_name="Texture2D", name="portrait", path_id=401, metadata={"width": 64, "height": 64}),
        _make_obj(8, class_name="Texture2D", name="portrait_alpha", path_id=402, metadata={"width": 32, "height": 32}),
        # Standalone mask and loose single-letter `a` suffix must NOT be falsely paired.
        _make_obj(9, class_name="Texture2D", name="standalone_mask_alpha", path_id=501),
        _make_obj(10, class_name="Texture2D", name="ending", path_id=502),
        _make_obj(11, class_name="Texture2D", name="endinga", path_id=503),
        # Sprite referencing RGB 101 without native alphaTexture inherits alpha 201.
        _make_obj(
            12,
            class_name="Sprite",
            name="char_002_amiya_sprite",
            path_id=601,
            metadata={"texture": {"cab_name": "cab-main", "path_id": 101}},
        ),
        # Sprite with native alphaTexture must not receive a duplicate plugin alpha member.
        _make_obj(
            13,
            class_name="Sprite",
            name="char_002_amiya_native_alpha",
            path_id=602,
            metadata={
                "texture": {"cab_name": "cab-main", "path_id": 101},
                "alpha_texture": {"cab_name": "cab-main", "path_id": 201},
            },
        ),
    ]

    pairs = resolve_alpha_pairs(objects)
    assert pairs[("cab-main", 101)].id == 2
    assert pairs[("cab-main", 102)].id == 4
    assert pairs[("cab-main", 401)].id == 8
    assert ("cab-main", 502) not in pairs

    container = ContainerRecord(
        id=1,
        content_sha256="0" * 64,
        plugin_id="arknights",
        container_type=ContainerType.UNITY_AB,
        status=ContainerStatus.OK,
        indexed_at=datetime(2026, 12, 17, tzinfo=UTC),
        vpath="chararts/char_002_amiya.ab",
    )
    assembled = assemble_arknights_assets("chararts/char_002_amiya.ab", container, objects)
    primary_ids = {m.object_id for a in assembled for m in a.members if m.role == "primary"}
    # Paired alpha Texture2Ds (2, 4, 8) are folded out of L5; standalone mask (9) and endinga (11) remain.
    assert {2, 4, 8}.isdisjoint(primary_ids)
    assert {1, 3, 7, 9, 10, 11, 12, 13}.issubset(primary_ids)

    by_primary = {a.members[0].object_id: a for a in assembled}
    assert [(m.object_id, m.role) for m in by_primary[1].members] == [(1, "primary"), (2, "alpha")]
    assert by_primary[1].metadata["alpha_merged"] is True
    assert [(m.object_id, m.role) for m in by_primary[3].members] == [(3, "primary"), (4, "alpha")]
    assert [(m.object_id, m.role) for m in by_primary[7].members] == [(7, "primary"), (8, "alpha")]
    assert [(m.object_id, m.role) for m in by_primary[12].members] == [(12, "primary"), (2, "alpha")]
    assert by_primary[12].metadata["alpha_merged"] is True
    assert [(m.object_id, m.role) for m in by_primary[13].members] == [(13, "primary")]
    assert "alpha_merged" not in by_primary[13].metadata


def test_combine_rgb_with_alpha_resize_bleeding_alpha8_and_r8() -> None:
    # 4x4 RGB with non-zero color in transparent top-left quadrant to test bleeding removal.
    rgb = Image.new("RGBA", (4, 4), (200, 100, 50, 255))
    # Half-resolution 2x2 grayscale alpha: top row transparent (0), bottom row opaque (255).
    alpha_gray = Image.new("RGBA", (2, 2), (0, 0, 0, 255))
    for x in range(2):
        alpha_gray.putpixel((x, 1), (255, 255, 255, 255))

    merged = combine_rgb_with_alpha(rgb, alpha_gray)
    assert merged.size == (4, 4)
    assert merged.getpixel((0, 0)) == (0, 0, 0, 0)
    assert merged.getpixel((0, 3)) == (200, 100, 50, 255)

    # Partial Alpha8 (R=G=B=0, mask stored in A channel).
    alpha8_partial = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    for y in range(2, 4):
        for x in range(4):
            alpha8_partial.putpixel((x, y), (0, 0, 0, 180))
    merged_a8 = combine_rgb_with_alpha(rgb, alpha8_partial, alpha_texture_format=TextureFormat.Alpha8)
    assert merged_a8.getpixel((0, 0)) == (0, 0, 0, 0)
    assert merged_a8.getpixel((0, 3)) == (200, 100, 50, 180)

    # Solid-opaque Alpha8 (R=G=B=0, A=255 everywhere) must remain opaque, not erased.
    alpha8_solid = Image.new("RGBA", (4, 4), (0, 0, 0, 255))
    merged_a8_solid = combine_rgb_with_alpha(rgb, alpha8_solid, alpha_texture_format=TextureFormat.Alpha8)
    assert merged_a8_solid.getpixel((0, 0)) == (200, 100, 50, 255)

    # Single-red-channel R8 / EAC_R mask (R=255, G=0, B=0) must preserve full 255 opacity.
    alpha_r8 = Image.new("RGB", (4, 4), (0, 0, 0))
    for y in range(2, 4):
        for x in range(4):
            alpha_r8.putpixel((x, y), (255, 0, 0))
    merged_r8 = combine_rgb_with_alpha(rgb, alpha_r8, alpha_texture_format=TextureFormat.R8)
    assert merged_r8.getpixel((0, 0)) == (0, 0, 0, 0)
    assert merged_r8.getpixel((0, 3)) == (200, 100, 50, 255)


def _build_synthetic_rgba_and_sprite_bundle(base_bundle_path: Path) -> bytes:
    """Mutates `media_basic.ab` to create an LZ4AK bundle with a Texture2D, Sprite, and Alpha pair."""
    env = UnityPy.load(base_bundle_path.read_bytes())

    icon_tex = None
    alpha_tex = None
    for reader in env.objects:
        if reader.type.name == "Texture2D":
            name = reader.peek_name()
            if name == "icon_single":
                icon_tex = reader.read()
            elif name == "checker_rgba":
                alpha_tex = reader.read()

    assert icon_tex is not None
    assert alpha_tex is not None

    # Create RGB image: top half bright red (250, 10, 10), bottom half bright green (10, 220, 20), all opaque.
    rgb_img = Image.new("RGBA", (32, 32), (250, 10, 10, 255))
    for y in range(16, 32):
        for x in range(32):
            rgb_img.putpixel((x, y), (10, 220, 20, 255))
    icon_tex.image = rgb_img
    icon_tex.save()

    # Half-resolution 16x16 alpha mask: top half transparent (0), bottom half opaque (255).
    mask_img = Image.new("RGBA", (16, 16), (0, 0, 0, 255))
    for y in range(8, 16):
        for x in range(16):
            mask_img.putpixel((x, y), (255, 255, 255, 255))
    alpha_tex.m_Name = "icon_single[alpha]"
    alpha_tex.image = mask_img
    alpha_tex.save()

    bundle_file: Any = env.file
    repacked_lz4 = bundle_file.save(packer="lz4")
    return repack_unityfs_as_lz4ak(repacked_lz4)


async def test_end_to_end_arknights_plugin_lz4ak_and_rgba_preview_export(
    tmp_path: Path,
    pytestconfig: pytest.Config,
) -> None:
    media_bundle = pytestconfig.rootpath / "tests" / "bundles" / "unity_2022" / "base" / "media_basic.ab"
    ak_dir = tmp_path / "ak_mount"
    ak_dir.mkdir()
    (ak_dir / "hot_update_list.json").write_text(
        '{"versionId": "test-2026", "abInfos": [{"name": "char_test.ab"}]}',
        encoding="utf-8",
    )
    (ak_dir / "char_test.ab").write_bytes(_build_synthetic_rgba_and_sprite_bundle(media_bundle))

    async with AppContext.create(discover_plugins=True) as ctx:
        assert any(p.plugin_id == "arknights" for p in ctx.plugins.list_plugins())

        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_ak"),
                mounts=[AddMountInput(path=str(ak_dir), priority=0)],
            )
        )
        probes = await ctx.plugins.probe_workspace(ws.id)
        assert probes[0].plugin_id == "arknights"
        assert probes[0].matched is True

        await ctx.plugins.set_workspace_plugin(ws.id, SetWorkspacePluginInput(plugin_id="arknights"))
        scan = await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))
        job = await ctx.jobs.wait_for_job(scan.job_id)
        assert job.status == JobStatus.COMPLETED
        assert job.result["plugin_id"] == "arknights"
        assert job.result["failed_containers"] == 0

        assets = (await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(limit=100))).items
        assert not any(a.name == "icon_single[alpha]" for a in assets)

        tex_asset = next(a for a in assets if a.name == "icon_single" and a.metadata.get("class_name") == "Texture2D")
        sprite_asset = next(a for a in assets if a.name == "icon_single" and a.metadata.get("class_name") == "Sprite")
        plain_tex = next(
            a for a in assets if a.name == "gradient_compressed" and a.metadata.get("class_name") == "Texture2D"
        )
        assert tex_asset.asset_type == LogicalAssetType.IMAGE
        assert tex_asset.metadata["alpha_merged"] is True
        assert sprite_asset.metadata["alpha_merged"] is True
        assert "alpha_merged" not in plain_tex.metadata

        # Verify both Texture2D and Sprite merged previews keep identical vertical orientation.
        _assert_top_transparent_bottom_green_png((await ctx.assets.render_preview(ws.id, tex_asset.id)).data)
        _assert_top_transparent_bottom_green_png((await ctx.assets.render_preview(ws.id, sprite_asset.id)).data)

        # Export a mixed batch (merged Texture2D + merged Sprite + non-alpha Texture2D) in a single load.
        export_dir = tmp_path / "exported"
        exp_job = await ctx.jobs.wait_for_job(
            (
                await ctx.assets.start_export_job(
                    ws.id,
                    ExportAssetsInput(
                        output_dir=str(export_dir),
                        asset_ids=[tex_asset.id, sprite_asset.id, plain_tex.id],
                    ),
                )
            ).job_id
        )
        assert exp_job.status == JobStatus.COMPLETED
        assert exp_job.result["failed_assets"] == 0
        assert exp_job.result["exported_files"] == 3
        assert exp_job.result["skipped_duplicates"] == 0
        assert set(exp_job.result["files"]) == {
            "image/icon_single.png",
            "image/icon_single$0.png",
            "image/gradient_compressed.png",
        }
        _assert_top_transparent_bottom_green_png((export_dir / "image" / "icon_single.png").read_bytes())
        _assert_top_transparent_bottom_green_png((export_dir / "image" / "icon_single$0.png").read_bytes())
        with Image.open(export_dir / "image" / "gradient_compressed.png") as plain_img:
            assert plain_img.size == (64, 64)
