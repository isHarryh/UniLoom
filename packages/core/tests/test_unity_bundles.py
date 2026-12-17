# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Integration tests for built-in Unity AssetBundle handling using Unity 2022.3 and 6000.3 bundles."""

import json
import os
import shutil
from io import BytesIO
from pathlib import Path

import fsspec
import pytest
from PIL import Image
from uniloom_core.context import AppContext
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models import (
    AddMountInput,
    AssetObjectListInput,
    ContainerListInput,
    ContainerStatus,
    ContainerType,
    ExportAssetsInput,
    JobStatus,
    LogicalAssetListInput,
    LogicalAssetType,
    OpenWorkspaceInput,
    ScanWorkspaceInput,
)
from uniloom_core.unity.media import _ensure_filename_extension
from uniloom_core.unity.parser import (
    _compile_pptr_plan,
    _extract_pptr_edges,
    infer_text_mime,
    load_unity_bytes,
    normalize_cab_name,
    parse_unity_or_raw_container,
)


@pytest.fixture(params=["unity_2022", "unity_6000"])
def bundles_root(pytestconfig: pytest.Config, request: pytest.FixtureRequest) -> Path:
    root = pytestconfig.rootpath / "tests" / "bundles" / str(request.param)
    assert root.is_dir(), f"Missing Unity test bundles at {root}"
    return root


def test_parser_truncated_header_and_binary_mime() -> None:
    minimal_trunc = parse_unity_or_raw_container("tiny_bad.ab", b"UnityFS\x00")
    assert minimal_trunc.status == ContainerStatus.FAILED
    assert minimal_trunc.container_type == ContainerType.UNITY_AB

    for binary_sample in (b"\x00" * 64, b"\x00\x01\x02\x03BIN"):
        mime, _, is_utf8 = infer_text_mime(binary_sample, ".bytes")
        assert mime == "application/octet-stream"
        assert is_utf8 is False

    trunc_mime, _, trunc_utf8 = infer_text_mime(b'{"partial": 1', "", is_truncated=True)
    assert trunc_mime == "text/plain; charset=utf-8"
    assert trunc_utf8 is True

    assert _ensure_filename_extension("config.v1", ".json") == "config.v1.json"
    assert _ensure_filename_extension("config.json", ".json") == "config.json"


def test_parse_external_pptr_never_scans_host_filesystem(bundles_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_bytes = (bundles_root / "base" / "model_3d.ab").read_bytes()

    def _forbid_fs(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("In-memory Unity parsing must not scan the host filesystem")

    monkeypatch.setattr(os, "scandir", _forbid_fs)
    monkeypatch.setattr(fsspec.AbstractFileSystem, "walk", _forbid_fs)

    parsed = parse_unity_or_raw_container("model_3d.ab", model_bytes)
    assert parsed.status == ContainerStatus.OK
    assert any(obj.container_path for obj in parsed.objects)
    assert any(dep.target_cab_name != dep.source_cab_name for dep in parsed.dependencies)

    env = load_unity_bytes(model_bytes)
    assert list(env.container.items())


def test_compiled_pptr_plan_matches_full_walk(bundles_root: Path) -> None:
    for bundle_file in sorted((bundles_root / "base").glob("*.ab")):
        env = load_unity_bytes(bundle_file.read_bytes())
        for reader in env.objects:
            if reader.byte_size == 0 or reader.assets_file is None:
                continue
            tree = reader.read_typetree()
            if not isinstance(tree, dict):
                continue
            cab = normalize_cab_name(reader.assets_file.name)
            externals = [normalize_cab_name(ext.path) for ext in reader.assets_file.externals]
            plan = _compile_pptr_plan(reader._get_typetree_node())
            expected = _extract_pptr_edges(
                tree, source_cab=cab, source_path_id=int(reader.path_id), externals=externals
            )
            actual = (
                _extract_pptr_edges(
                    tree,
                    source_cab=cab,
                    source_path_id=int(reader.path_id),
                    externals=externals,
                    plan=plan,
                )
                if plan is not None
                else set()
            )
            assert actual == expected


async def test_variants_compression_and_fault_isolation(tmp_path: Path, bundles_root: Path) -> None:
    variants_dir = bundles_root / "variants"
    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_variants"),
                mounts=[AddMountInput(path=str(variants_dir), priority=0)],
            )
        )

        scan = await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))
        job = await ctx.jobs.wait_for_job(scan.job_id)
        assert job.status == JobStatus.COMPLETED
        assert job.result["plugin_id"] is None
        assert job.result["indexed_containers"] == 4
        assert job.result["failed_containers"] == 1

        containers = await ctx.assets.list_containers(ws.id, ContainerListInput(limit=20))
        by_vpath = {c.vpath: c for c in containers.items}
        assert by_vpath["sample_lz4.ab"].status == ContainerStatus.OK
        assert by_vpath["sample_lz4.ab"].container_type == ContainerType.UNITY_AB
        assert by_vpath["sample_lzma.ab"].status == ContainerStatus.OK
        assert by_vpath["sample_lzma.ab"].container_type == ContainerType.UNITY_AB
        assert by_vpath["sample_bad_truncated.ab"].status == ContainerStatus.FAILED
        assert by_vpath["sample_bad_truncated.ab"].container_type == ContainerType.UNITY_AB
        assert by_vpath["sample_bad_truncated.ab"].error_message
        assert by_vpath["sample_fake_file.ab"].status == ContainerStatus.OK
        assert by_vpath["sample_fake_file.ab"].container_type == ContainerType.RAW_FILE

        # Coexisting bundles sharing the same CAB name must resolve intra-container dependencies deterministically.
        lz4_container_id = by_vpath["sample_lz4.ab"].id
        lz4_objs = await ctx.assets.list_objects(ws.id, AssetObjectListInput(container_id=lz4_container_id, limit=20))
        lz4_ab_obj = next(o for o in lz4_objs.items if o.class_name == "AssetBundle")
        lz4_ab_deps = await ctx.assets.get_object_dependencies(ws.id, lz4_ab_obj.id)
        assert lz4_ab_deps.outgoing
        assert all(edge.target_vpath == "sample_lz4.ab" for edge in lz4_ab_deps.outgoing)
        lz4_tex_obj = next(o for o in lz4_objs.items if o.class_name == "Texture2D")
        lz4_tex_deps = await ctx.assets.get_object_dependencies(ws.id, lz4_tex_obj.id)
        assert lz4_tex_deps.incoming
        assert all(edge.source_vpath == "sample_lz4.ab" for edge in lz4_tex_deps.incoming)

        # Verify LZ4 and LZMA decode to identical image/text payloads and preserve real container paths.
        assets = await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(limit=100))
        lz4_assets = {a.name: a for a in assets.items if a.source_vpath == "sample_lz4.ab"}
        lzma_assets = {a.name: a for a in assets.items if a.source_vpath == "sample_lzma.ab"}
        assert set(lz4_assets.keys()) == set(lzma_assets.keys())
        assert lz4_assets["story_zh_en"].display_path == "assets/uniloomfixtures/text/story_zh_en.txt"

        lz4_text = await ctx.assets.render_preview(ws.id, lz4_assets["story_zh_en"].id)
        lzma_text = await ctx.assets.render_preview(ws.id, lzma_assets["story_zh_en"].id)
        assert lz4_text.data == lzma_text.data
        assert "测试干员" in lz4_text.data.decode("utf-8")

        lz4_png = await ctx.assets.render_preview(ws.id, lz4_assets["checker_rgba"].id)
        lzma_png = await ctx.assets.render_preview(ws.id, lzma_assets["checker_rgba"].id)
        assert lz4_png.data == lzma_png.data

        fake_assets = [a for a in assets.items if a.source_vpath == "sample_fake_file.ab"]
        assert len(fake_assets) == 1
        fake_preview = await ctx.assets.render_preview(ws.id, fake_assets[0].id)
        assert fake_preview.data.decode("utf-8").startswith("This is not a UnityFS bundle.")


async def test_base_bundles_media_previews_and_container_paths(tmp_path: Path, bundles_root: Path) -> None:
    base_dir = bundles_root / "base"
    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_preview"),
                mounts=[AddMountInput(path=str(base_dir), priority=0)],
            )
        )
        scan = await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(label="base-v1"))
        assert (await ctx.jobs.wait_for_job(scan.job_id)).status == JobStatus.COMPLETED

        idx_job = await ctx.jobs.wait_for_job((await ctx.assets.start_index_job(ws.id)).job_id)
        assert idx_job.status == JobStatus.COMPLETED
        assert idx_job.result["indexed_containers"] == 4
        assert idx_job.result["failed_containers"] == 0

        assets_page = await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(limit=200))
        by_key = {(a.name, a.asset_type, str(a.metadata.get("class_name"))): a for a in assets_page.items}
        assert len(by_key) == len(assets_page.items)

        # Verify Texture2D, compressed Texture2D, standalone Sprite, and SpriteAtlas-packed Sprites.
        for name, cls_name, expected_size in (
            ("checker_rgba", "Texture2D", (64, 64)),
            ("gradient_compressed", "Texture2D", (64, 64)),
            ("icon_single", "Texture2D", (32, 32)),
            ("icon_single", "Sprite", (32, 32)),
            ("atlas_item_a", "Sprite", (32, 32)),
            ("atlas_item_b", "Sprite", (32, 32)),
            ("portrait_rgb", "Texture2D", (64, 64)),
            ("portrait_alpha", "Texture2D", (64, 64)),
        ):
            asset = by_key[(name, LogicalAssetType.IMAGE, cls_name)]
            assert asset.display_path.startswith("assets/uniloomfixtures/")
            payload = await ctx.assets.render_preview(ws.id, asset.id)
            assert payload.media_type == "image/png"
            with Image.open(BytesIO(payload.data)) as img:
                assert img.size == expected_size

        # Verify AudioClip Vorbis decoding produces valid RIFF/WAVE audio and doesn't lie in preview_mime.
        audio_asset = by_key[("beep_440hz", LogicalAssetType.AUDIO, "AudioClip")]
        assert audio_asset.preview_mime is None
        audio_preview = await ctx.assets.render_preview(ws.id, audio_asset.id)
        assert audio_preview.media_type == "audio/wav"
        assert audio_preview.data[:4] == b"RIFF"
        assert audio_preview.data[8:12] == b"WAVE"

        # Verify UTF-8 text, JSON config (MIME agrees with stored preview_mime), and binary TextAsset.
        txt_asset = by_key[("story_zh_en", LogicalAssetType.TEXT, "TextAsset")]
        txt_preview = await ctx.assets.render_preview(ws.id, txt_asset.id)
        assert txt_asset.preview_mime == txt_preview.media_type
        assert "UniLoom 测试文本 v1" in txt_preview.data.decode("utf-8")

        json_asset = by_key[("config", LogicalAssetType.TEXT, "TextAsset")]
        json_preview = await ctx.assets.render_preview(ws.id, json_asset.id)
        assert json_asset.preview_mime == "application/json"
        assert json_preview.media_type == "application/json"
        assert json.loads(json_preview.data.decode("utf-8"))["schema_version"] == 1

        bin_asset = by_key[("raw_payload", LogicalAssetType.BINARY, "TextAsset")]
        bin_preview = await ctx.assets.render_preview(ws.id, bin_asset.id)
        assert bin_asset.preview_mime == "application/octet-stream"
        assert bin_preview.media_type == "application/octet-stream"
        assert bin_preview.data == bytes([0x55, 0x4C, 0x00, 0x01, 0xDE, 0xAD, 0xBE, 0xEF])

        # Verify non-previewable Mesh rejects preview with PREVIEW_UNSUPPORTED.
        mesh_asset = by_key[("unit_cube", LogicalAssetType.MESH, "Mesh")]
        assert mesh_asset.previewable is False
        with pytest.raises(UniLoomError) as unsupported:
            await ctx.assets.render_preview(ws.id, mesh_asset.id)
        assert unsupported.value.code == ErrorCode.PREVIEW_UNSUPPORTED


async def test_cross_bundle_pptr_dependencies(tmp_path: Path, bundles_root: Path) -> None:
    base_dir = bundles_root / "base"
    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_deps"),
                mounts=[AddMountInput(path=str(base_dir), priority=0)],
            )
        )
        job = await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))).job_id
        )
        assert job.status == JobStatus.COMPLETED

        mat_objects = await ctx.assets.list_objects(ws.id, AssetObjectListInput(class_name="Material", limit=20))
        tex_objects = await ctx.assets.list_objects(
            ws.id, AssetObjectListInput(class_name="Texture2D", query="shared_albedo", limit=20)
        )
        assert len(mat_objects.items) == 1
        assert len(tex_objects.items) == 1
        mat_obj = mat_objects.items[0]
        shared_tex_obj = tex_objects.items[0]
        assert shared_tex_obj.container_path == "assets/uniloomfixtures/textures/shared_albedo.png"
        assert mat_obj.metadata["tex_envs"]["_MainTex"] == {
            "cab_name": shared_tex_obj.cab_name,
            "path_id": shared_tex_obj.path_id,
        }

        sprite_objects = await ctx.assets.list_objects(
            ws.id, AssetObjectListInput(class_name="Sprite", query="icon_single", limit=20)
        )
        icon_tex_objects = await ctx.assets.list_objects(
            ws.id, AssetObjectListInput(class_name="Texture2D", query="icon_single", limit=20)
        )
        assert len(sprite_objects.items) == 1
        assert len(icon_tex_objects.items) == 1
        assert sprite_objects.items[0].metadata["texture"] == {
            "cab_name": icon_tex_objects.items[0].cab_name,
            "path_id": icon_tex_objects.items[0].path_id,
        }

        mat_deps = await ctx.assets.get_object_dependencies(ws.id, mat_obj.id)
        assert any(
            edge.resolved_target_object_id == shared_tex_obj.id and edge.target_vpath == "shared_tex.ab"
            for edge in mat_deps.outgoing
        )
        tex_deps = await ctx.assets.get_object_dependencies(ws.id, shared_tex_obj.id)
        assert any(
            edge.source_object_id == mat_obj.id and edge.source_vpath == "model_3d.ab" for edge in tex_deps.incoming
        )


async def test_batch_export_guards_sanitization_and_dedup(tmp_path: Path, bundles_root: Path) -> None:
    base_dir = bundles_root / "base"
    ws_dir = tmp_path / "ws_export"
    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(ws_dir),
                mounts=[AddMountInput(path=str(base_dir), priority=0)],
            )
        )
        job = await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))).job_id
        )
        assert job.status == JobStatus.COMPLETED

        # Exporting into read-only mount root or .uniloom/ metadata directory is rejected.
        for forbidden in (base_dir, ws_dir / ".uniloom", ws_dir / ".uniloom" / "sub"):
            with pytest.raises(UniLoomError) as bad_export:
                await ctx.assets.start_export_job(ws.id, ExportAssetsInput(output_dir=str(forbidden)))
            assert bad_export.value.code == ErrorCode.EXPORT_INVALID_PATH

        export_dir = tmp_path / "exported"
        exp1_job = await ctx.jobs.wait_for_job(
            (await ctx.assets.start_export_job(ws.id, ExportAssetsInput(output_dir=str(export_dir)))).job_id
        )
        assert exp1_job.status == JobStatus.COMPLETED
        assert exp1_job.result["failed_assets"] == 0
        total_written = exp1_job.result["exported_files"]
        assert total_written == 17

        # Verify Mesh OBJ geometry, sanitized atlas texture name, valid UTF-8 JSON export, and binary payload.
        obj_text = (export_dir / "mesh" / "unit_cube.obj").read_text(encoding="utf-8")
        assert "\nv " in f"\n{obj_text}"
        assert "\nf " in f"\n{obj_text}"
        mat_json = json.loads((export_dir / "material" / "unit_cube.json").read_text(encoding="utf-8"))
        assert mat_json["m_Name"] == "unit_cube"
        assert (export_dir / "binary" / "raw_payload.bytes").read_bytes() == bytes(
            [0x55, 0x4C, 0x00, 0x01, 0xDE, 0xAD, 0xBE, 0xEF]
        )
        image_names = {p.name for p in (export_dir / "image").iterdir()}
        assert "icon_single.png" in image_names
        assert any("#" in name for name in image_names)

        # Re-exporting into the same directory deduplicates every file by content hash.
        exp2_job = await ctx.jobs.wait_for_job(
            (await ctx.assets.start_export_job(ws.id, ExportAssetsInput(output_dir=str(export_dir)))).job_id
        )
        assert exp2_job.status == JobStatus.COMPLETED
        assert exp2_job.result["exported_files"] == 0
        assert exp2_job.result["skipped_duplicates"] == total_written

    # Self-mounted workspace also blocks exporting directly to its root directory.
    embedded_dir = tmp_path / "embedded_ws"
    shutil.copytree(base_dir, embedded_dir)
    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(OpenWorkspaceInput(workspace_dir=str(embedded_dir), mount_self=True))
        await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))).job_id
        )
        for forbidden_self in (".", "exports"):
            with pytest.raises(UniLoomError) as self_root_err:
                await ctx.assets.start_export_job(ws.id, ExportAssetsInput(output_dir=forbidden_self))
            assert self_root_err.value.code == ErrorCode.EXPORT_INVALID_PATH


async def test_hotfix_overlay_incremental_reuse_and_snapshot_switch(tmp_path: Path, bundles_root: Path) -> None:
    base_dir = bundles_root / "base"
    hotfix_dir = bundles_root / "hotfix"

    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_overlay"),
                mounts=[AddMountInput(path=str(base_dir), priority=0)],
            )
        )

        s1_job = await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(label="v1", auto_index=True))).job_id
        )
        assert s1_job.status == JobStatus.COMPLETED
        snap_1 = s1_job.result["snapshot_id"]
        assert s1_job.result["indexed_containers"] == 4
        assert s1_job.result["reused_containers"] == 0
        s1_objs = await ctx.assets.list_objects(ws.id, AssetObjectListInput(limit=1))
        assert s1_job.result["object_count"] == s1_objs.total

        # Duplicate bundle copies in the same snapshot must still yield a deduplicated object_count.
        dup_dir = tmp_path / "dup_mount"
        dup_dir.mkdir()
        shutil.copy2(base_dir / "shared_tex.ab", dup_dir / "shared_tex_copy.ab")
        dup_mount = await ctx.workspaces.add_mount(ws.id, AddMountInput(path=str(dup_dir), priority=1))
        dup_job = await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(label="dup", auto_index=True))).job_id
        )
        assert dup_job.status == JobStatus.COMPLETED
        assert dup_job.result["reused_containers"] == 5
        assert dup_job.result["object_count"] == s1_objs.total
        await ctx.workspaces.remove_mount(ws.id, dup_mount.id)

        # Add high-priority hotfix mount containing same-size modified media_basic.ab.
        await ctx.workspaces.add_mount(ws.id, AddMountInput(path=str(hotfix_dir), priority=10))
        s2_job = await ctx.jobs.wait_for_job(
            (await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(label="v2", auto_index=True))).job_id
        )
        assert s2_job.status == JobStatus.COMPLETED
        assert s2_job.result["indexed_containers"] == 1
        assert s2_job.result["reused_containers"] == 3
        s2_objs = await ctx.assets.list_objects(ws.id, AssetObjectListInput(limit=1))
        assert s2_job.result["object_count"] == s2_objs.total

        v2_configs = await ctx.assets.list_logical_assets(
            ws.id, LogicalAssetListInput(asset_type=LogicalAssetType.TEXT, query="config")
        )
        assert v2_configs.total == 1
        v2_json = json.loads((await ctx.assets.render_preview(ws.id, v2_configs.items[0].id)).data.decode("utf-8"))
        assert v2_json["schema_version"] == 2

        # Activating snapshot 1 restores the v1 logical asset view without re-indexing.
        await ctx.workspaces.activate_snapshot(ws.id, snap_1)
        v1_configs = await ctx.assets.list_logical_assets(
            ws.id, LogicalAssetListInput(asset_type=LogicalAssetType.TEXT, query="config")
        )
        assert v1_configs.total == 1
        v1_json = json.loads((await ctx.assets.render_preview(ws.id, v1_configs.items[0].id)).data.decode("utf-8"))
        assert v1_json["schema_version"] == 1
