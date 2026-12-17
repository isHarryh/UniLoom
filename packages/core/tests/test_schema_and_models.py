# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for SQLite migrations, blob hash reuse, plugin binding, and FTS5/LIKE search."""

import asyncio
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest
from uniloom_core.context import AppContext
from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models import (
    AddMountInput,
    ContainerStatus,
    ContainerType,
    JobStatus,
    LogicalAssetListInput,
    LogicalAssetType,
    OpenWorkspaceInput,
    ProbeResult,
    ScanWorkspaceInput,
    SetWorkspacePluginInput,
    VfsEntryType,
    VfsSearchField,
)
from uniloom_core.pipeline import indexer
from uniloom_core.plugins.protocols import (
    AssembledLogicalAsset,
    AssembledMember,
    ParsedContainerResult,
    ParsedObjectData,
)
from uniloom_core.plugins.registry import PluginRegistry
from uniloom_core.storage.database import LocalBlobInput, VirtualFileInput, WorkspaceDatabase
from uniloom_core.unity import DefaultUnityHandler


class _StubPlugin(DefaultUnityHandler):
    plugin_id = "stub-game"
    display_name = "Stub Game"
    version = "0.1.0"

    def probe(self, workspace_root: Path, mount_roots: list[Path]) -> ProbeResult:
        return ProbeResult(plugin_id=self.plugin_id, matched=True, score=0.9, reason="Matched stub game")


async def test_migration_is_idempotent_and_creates_expected_tables(tmp_path: Path) -> None:
    db_path = tmp_path / ".uniloom" / "workspace.db"
    db = WorkspaceDatabase(db_path)
    await db.initialize()
    assert await db.get_schema_versions() == [1, 2]
    await db.close()

    await db.initialize()
    assert await db.get_schema_versions() == [1, 2]
    await db.close()

    async with (
        aiosqlite.connect(db_path) as conn,
        conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cur,
    ):
        tables = {
            str(row[0])
            for row in await cur.fetchall()
            if not str(row[0]).startswith("sqlite_") and "_fts_" not in str(row[0])
        }

    assert tables == {
        "schema_migrations",
        "blobs",
        "snapshots",
        "virtual_files",
        "virtual_files_fts",
        "containers",
        "snapshot_containers",
        "asset_objects",
        "asset_dependencies",
        "logical_assets",
        "logical_asset_members",
        "logical_assets_fts",
    }


async def test_local_blobs_reuse_hash_deduplicate_objects_and_reset_on_change(tmp_path: Path) -> None:
    db = WorkspaceDatabase(tmp_path / ".uniloom" / "workspace.db")
    await db.initialize()
    try:
        await db.write_local_snapshot(
            snapshot_id="snap-1",
            label="S1",
            version_tag=None,
            metadata={},
            blobs=[
                LocalBlobInput(mount_id="m1", local_path="a.ab", size=100, mtime_ns=1000),
                LocalBlobInput(mount_id="m2", local_path="b.ab", size=100, mtime_ns=2000),
            ],
            entries=[
                VirtualFileInput("a.ab", "a.ab", None, VfsEntryType.FILE, 100, 0, blob_key=("m1", "a.ab")),
                VirtualFileInput("b.ab", "b.ab", None, VfsEntryType.FILE, 100, 1, blob_key=("m2", "b.ab")),
            ],
        )

        files = await db.list_snapshot_files_for_indexing("snap-1")
        assert len(files) == 2

        # Bind both virtual files to the same content-addressed container (built-in mode: plugin_id=None).
        saved = await db.save_indexed_batch(
            blob_sha256_updates=[(item.blob_id, "same-sha256-digest") for item in files],
            plugin_id=None,
            parsed_items=[
                (
                    "same-sha256-digest",
                    ParsedContainerResult(
                        container_type=ContainerType.UNITY_AB,
                        status=ContainerStatus.OK,
                        objects=[
                            ParsedObjectData(cab_name="cab-1", path_id=10, class_name="Texture2D", name="shared_tex")
                        ],
                    ),
                )
            ],
        )
        container, objs = saved["same-sha256-digest"]
        assert container.plugin_id is None
        reused = await db.save_indexed_batch(
            blob_sha256_updates=[],
            plugin_id=None,
            parsed_items=[
                (
                    "same-sha256-digest",
                    ParsedContainerResult(container_type=ContainerType.UNITY_AB, status=ContainerStatus.OK),
                )
            ],
        )
        reused_container, _ = reused["same-sha256-digest"]
        assert reused_container.id == container.id
        await db.begin_snapshot_index_staging()
        try:
            await db.stage_snapshot_index_batch(
                bindings=[(files[0].virtual_file_id, container.id), (files[1].virtual_file_id, container.id)],
                logical_assets=[
                    AssembledLogicalAsset(
                        asset_key="k1",
                        asset_type=LogicalAssetType.IMAGE,
                        name='img_"100%"_ok',
                        display_path='dir/img_"100%"_ok.png',
                        source_vpath="a.ab",
                        preview_mime="image/png",
                        previewable=True,
                        members=[AssembledMember(object_id=objs[0].id)],
                    ),
                    AssembledLogicalAsset(
                        asset_key="k2",
                        asset_type=LogicalAssetType.MESH,
                        name="cube_mesh",
                        display_path="dir/cube_mesh",
                        source_vpath="a.ab",
                        previewable=False,
                        members=[AssembledMember(object_id=objs[0].id)],
                    ),
                ],
            )
            await db.commit_snapshot_index_staging(snapshot_id="snap-1", plugin_id=None)
        finally:
            await db.cleanup_snapshot_index_staging()

        listed_objs, obj_total = await db.list_asset_objects(
            snapshot_id="snap-1", container_id=None, class_name=None, query="", offset=0, limit=10
        )
        assert obj_total == 1
        assert len(listed_objs) == 1
        assert listed_objs[0].source_vpath == "a.ab"

        # Verify logical asset search: short LIKE escapes, quoted FTS5, NUL-byte safety, and asset type filter.
        pct_items, pct_total = await db.list_logical_assets(
            snapshot_id="snap-1", asset_type=None, query="%", offset=0, limit=10
        )
        assert pct_total == 1
        assert pct_items[0].asset_key == "k1"

        quote_items, quote_total = await db.list_logical_assets(
            snapshot_id="snap-1", asset_type=None, query='"100%"', offset=0, limit=10
        )
        assert quote_total == 1
        assert quote_items[0].asset_key == "k1"

        nul_items, nul_total = await db.list_logical_assets(
            snapshot_id="snap-1", asset_type=None, query="abc\x00def", offset=0, limit=10
        )
        assert nul_total == 0
        assert nul_items == []

        mesh_items, mesh_total = await db.list_logical_assets(
            snapshot_id="snap-1", asset_type=LogicalAssetType.MESH, query="", offset=0, limit=10
        )
        assert mesh_total == 1
        assert mesh_items[0].asset_key == "k2"

        # Re-scanning with identical (size, mtime_ns) preserves sha256; changing mtime_ns clears it.
        await db.write_local_snapshot(
            snapshot_id="snap-2",
            label="S2",
            version_tag=None,
            metadata={},
            blobs=[
                LocalBlobInput(mount_id="m1", local_path="a.ab", size=100, mtime_ns=1000),
                LocalBlobInput(mount_id="m2", local_path="b.ab", size=100, mtime_ns=9999),
            ],
            entries=[
                VirtualFileInput("a.ab", "a.ab", None, VfsEntryType.FILE, 100, 0, blob_key=("m1", "a.ab")),
                VirtualFileInput("b.ab", "b.ab", None, VfsEntryType.FILE, 100, 1, blob_key=("m2", "b.ab")),
            ],
        )

        files_v2 = {item.vpath: item for item in await db.list_snapshot_files_for_indexing("snap-2")}
        assert files_v2["a.ab"].sha256 == "same-sha256-digest"
        assert files_v2["b.ab"].sha256 is None
    finally:
        await db.close()


async def test_plugin_entry_point_discovery_and_probe_ranking(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class _RankedPlugin(DefaultUnityHandler):
        display_name = "Ranked"
        version = "0.1.0"

        def __init__(self, pid: str, *, matched: bool, score: float, fail_probe: bool = False) -> None:
            self.plugin_id = pid
            self._matched = matched
            self._score = score
            self._fail_probe = fail_probe

        def probe(self, workspace_root: Path, mount_roots: list[Path]) -> ProbeResult:
            if self._fail_probe:
                raise OSError("probe I/O failure")
            return ProbeResult(plugin_id=self.plugin_id, matched=self._matched, score=self._score)

    def _broken_loader() -> None:
        raise RuntimeError("broken entry point")

    fake_eps = [
        SimpleNamespace(name="ep_broken", load=_broken_loader),
        SimpleNamespace(name="ep_alpha", load=lambda: _RankedPlugin("alpha", matched=True, score=0.5)),
        SimpleNamespace(name="ep_beta", load=lambda: _RankedPlugin("beta", matched=True, score=0.9)),
        SimpleNamespace(
            name="ep_zeta",
            load=lambda: _RankedPlugin("zeta", matched=True, score=1.0, fail_probe=True),
        ),
    ]
    monkeypatch.setattr(metadata, "entry_points", lambda *, group: fake_eps if group == "uniloom.plugins" else [])

    registry = PluginRegistry()
    discovered = registry.discover()
    assert [p.plugin_id for p in discovered] == ["alpha", "beta", "zeta"]
    assert [p.plugin_id for p in registry.list_plugins()] == ["alpha", "beta", "zeta"]

    probes = registry.probe_all(tmp_path, [])
    assert [p.plugin_id for p in probes] == ["beta", "alpha", "zeta"]
    assert probes[2].matched is False
    assert "probe I/O failure" in probes[2].reason


async def test_plugin_registration_switch_persistence_and_job_conflict(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws_plugin"
    (ws_dir / "note.txt").parent.mkdir(parents=True, exist_ok=True)
    (ws_dir / "note.txt").write_text("hello", encoding="utf-8")

    async with AppContext.create(discover_plugins=False) as ctx:
        assert ctx.plugins.list_plugins() == []
        assert isinstance(ctx.plugin_registry.resolve_handler(None), DefaultUnityHandler)

        ws = await ctx.workspaces.open_workspace(OpenWorkspaceInput(workspace_dir=str(ws_dir), mount_self=True))
        assert ws.plugin_id is None
        assert await ctx.plugins.probe_workspace(ws.id) == []

        scan = await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(label="raw"))
        await ctx.jobs.wait_for_job(scan.job_id)
        unindexed_snap = (await ctx.workspaces.list_snapshots(ws.id))[0]
        assert unindexed_snap.indexed_at is None
        assert unindexed_snap.indexed_plugin_id is None

        await ctx.jobs.wait_for_job((await ctx.assets.start_index_job(ws.id)).job_id)
        builtin_snap = (await ctx.workspaces.list_snapshots(ws.id))[0]
        assert builtin_snap.indexed_at is not None
        assert builtin_snap.indexed_plugin_id is None

        ctx.plugin_registry.register(_StubPlugin())
        assert [p.plugin_id for p in ctx.plugins.list_plugins()] == ["stub-game"]
        probes = await ctx.plugins.probe_workspace(ws.id)
        assert len(probes) == 1
        assert probes[0].plugin_id == "stub-game"
        assert probes[0].matched is True

        with pytest.raises(UniLoomError) as missing:
            await ctx.plugins.set_workspace_plugin(ws.id, SetWorkspacePluginInput(plugin_id="unknown-plugin"))
        assert missing.value.code == ErrorCode.PLUGIN_NOT_FOUND

        # Active workspace job blocks plugin switching with JOB_CONFLICT.
        started = asyncio.Event()
        release = asyncio.Event()

        async def _blocking(_: object) -> dict[str, str]:
            started.set()
            await release.wait()
            return {}

        job = await ctx.jobs.submit(
            title="Blocking",
            runner=_blocking,
            exclusive_keys={f"workspace:{ws.id}:pipeline"},
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        with pytest.raises(UniLoomError) as conflict:
            await ctx.plugins.set_workspace_plugin(ws.id, SetWorkspacePluginInput(plugin_id="stub-game"))
        assert conflict.value.code == ErrorCode.JOB_CONFLICT

        release.set()
        await ctx.jobs.wait_for_job(job.id)

        switched = await ctx.plugins.set_workspace_plugin(ws.id, SetWorkspacePluginInput(plugin_id="stub-game"))
        assert switched.plugin_id == "stub-game"

        await ctx.jobs.wait_for_job((await ctx.assets.start_index_job(ws.id)).job_id)
        plugin_snap = (await ctx.workspaces.list_snapshots(ws.id))[0]
        assert plugin_snap.indexed_at is not None
        assert plugin_snap.indexed_plugin_id == "stub-game"

    # Reopening from disk preserves the switched plugin_id, and binding None unbinds back to built-in mode.
    async with AppContext.create(discover_plugins=False) as fresh_ctx:
        reopened = await fresh_ctx.workspaces.open_workspace(
            OpenWorkspaceInput(workspace_dir=str(ws_dir), create_if_missing=False)
        )
        assert reopened.plugin_id == "stub-game"

        unbound = await fresh_ctx.plugins.set_workspace_plugin(reopened.id, SetWorkspacePluginInput(plugin_id=None))
        assert unbound.plugin_id is None

    async with AppContext.create(discover_plugins=False) as verify_ctx:
        reopened_default = await verify_ctx.workspaces.open_workspace(
            OpenWorkspaceInput(workspace_dir=str(ws_dir), create_if_missing=False)
        )
        assert reopened_default.plugin_id is None


async def test_search_fts5_quotes_nul_empty_and_like_escapes(tmp_path: Path) -> None:
    db = WorkspaceDatabase(tmp_path / ".uniloom" / "workspace.db")
    await db.initialize()

    try:
        await db.write_local_snapshot(
            snapshot_id="snap-q",
            label="Query Edge Cases",
            version_tag=None,
            metadata={},
            blobs=[],
            entries=[
                VirtualFileInput('quote"name.ab', 'quote"name.ab', None, VfsEntryType.FILE, 1, 0),
                VirtualFileInput("under_score.ab", "under_score.ab", None, VfsEntryType.FILE, 1, 0),
                VirtualFileInput("c_100%.ab", "c_100%.ab", None, VfsEntryType.FILE, 1, 0),
            ],
        )

        _, all_total = await db.search_vfs_entries(
            snapshot_id="snap-q", query="", field=VfsSearchField.PATH, offset=0, limit=10
        )
        assert all_total == 3

        q_items, q_total = await db.search_vfs_entries(
            snapshot_id="snap-q", query='te"na', field=VfsSearchField.NAME, offset=0, limit=10
        )
        assert q_total == 1
        assert q_items[0].name == 'quote"name.ab'

        _, nul_total = await db.search_vfs_entries(
            snapshot_id="snap-q", query="abc\x00def", field=VfsSearchField.NAME, offset=0, limit=10
        )
        assert nul_total == 0

        pct_items, pct_total = await db.search_vfs_entries(
            snapshot_id="snap-q", query="%", field=VfsSearchField.NAME, offset=0, limit=10
        )
        assert pct_total == 1
        assert pct_items[0].name == "c_100%.ab"

        u_items, u_total = await db.search_vfs_entries(
            snapshot_id="snap-q", query="_", field=VfsSearchField.NAME, offset=0, limit=10
        )
        assert u_total == 2
        assert {i.name for i in u_items} == {"under_score.ab", "c_100%.ab"}
    finally:
        await db.close()


async def test_batched_staging_and_rollback_atomicity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_dir = tmp_path / "src_files"
    src_dir.mkdir()
    for i in range(5):
        (src_dir / f"note_{i}.txt").write_text(f"payload {i}", encoding="utf-8")

    monkeypatch.setattr(indexer, "_INDEX_BATCH_SIZE", 2)
    monkeypatch.setattr(indexer, "_STAGE_BATCH_FILES", 2)

    stage_calls = 0
    original_stage = WorkspaceDatabase.stage_snapshot_index_batch

    async def _counting_stage(self: WorkspaceDatabase, **kwargs: Any) -> None:
        nonlocal stage_calls
        stage_calls += 1
        await original_stage(self, **kwargs)

    monkeypatch.setattr(WorkspaceDatabase, "stage_snapshot_index_batch", _counting_stage)

    async with AppContext.create(discover_plugins=False) as ctx:
        ws = await ctx.workspaces.open_workspace(
            OpenWorkspaceInput(
                workspace_dir=str(tmp_path / "ws_staged"),
                mounts=[AddMountInput(path=str(src_dir), priority=0)],
            )
        )
        scan = await ctx.workspaces.start_scan_job(ws.id, ScanWorkspaceInput(auto_index=True))
        job = await ctx.jobs.wait_for_job(scan.job_id)
        assert job.status == JobStatus.COMPLETED
        assert job.result["logical_asset_count"] == 5
        # 5 files with batch size 2 => 3 stage flushes (2 + 2 + 1).
        assert stage_calls == 3

        page = await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(limit=20))
        assert page.total == 5
        assert {a.name for a in page.items} == {f"note_{i}.txt" for i in range(5)}
        for asset in page.items:
            detail = await ctx.assets.get_logical_asset(ws.id, asset.id)
            assert len(detail.members) == 1
            assert detail.members[0].role == "primary"

        # FTS5 triggers fired cleanly during atomic commit.
        search_page = await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(query="note_3", limit=20))
        assert search_page.total == 1
        assert search_page.items[0].name == "note_3.txt"

        # Mid-indexing failure after staging batch 1 must keep the committed snapshot index intact.
        fail_after = 0

        async def _failing_stage(self: WorkspaceDatabase, **kwargs: Any) -> None:
            nonlocal fail_after
            fail_after += 1
            await original_stage(self, **kwargs)
            if fail_after >= 2:
                raise RuntimeError("Simulated mid-index failure")

        monkeypatch.setattr(WorkspaceDatabase, "stage_snapshot_index_batch", _failing_stage)
        reidx = await ctx.assets.start_index_job(ws.id)
        failed_job = await ctx.jobs.wait_for_job(reidx.job_id)
        assert failed_job.status == JobStatus.FAILED

        after_fail = await ctx.assets.list_logical_assets(ws.id, LogicalAssetListInput(limit=20))
        assert after_fail.total == 5
        assert {a.name for a in after_fail.items} == {f"note_{i}.txt" for i in range(5)}
