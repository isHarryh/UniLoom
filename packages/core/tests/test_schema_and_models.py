# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Tests for SQLite migrations, blob hash reuse, plugin binding, and FTS5/LIKE search."""

import asyncio
from importlib import metadata, resources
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
from uniloom_core.storage.asset_repo import StagedLogicalAsset
from uniloom_core.storage.database import (
    LocalBlobInput,
    VirtualFileInput,
    WorkspaceDatabase,
    _split_sql_statements,
)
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
    assert await db.get_schema_versions() == [1, 2, 3]
    await db.close()

    await db.initialize()
    assert await db.get_schema_versions() == [1, 2, 3]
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
        async with conn.execute("PRAGMA foreign_key_check") as fk_cur:
            assert await fk_cur.fetchall() == []

    assert tables == {
        "schema_migrations",
        "blobs",
        "snapshots",
        "virtual_files",
        "virtual_files_fts",
        "cab_names",
        "object_classes",
        "dependency_relations",
        "snapshot_keys",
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
                staged_assets=[
                    StagedLogicalAsset(
                        virtual_file_id=files[0].virtual_file_id,
                        asset=AssembledLogicalAsset(
                            asset_key="k1",
                            asset_type=LogicalAssetType.IMAGE,
                            name='img_"100%"_ok',
                            display_path='dir/img_"100%"_ok.png',
                            source_vpath="a.ab",
                            preview_mime="image/png",
                            previewable=True,
                            members=[AssembledMember(object_id=objs[0].id)],
                        ),
                        primary_cab_name=objs[0].cab_name,
                        primary_path_id=objs[0].path_id,
                    ),
                    StagedLogicalAsset(
                        virtual_file_id=files[0].virtual_file_id,
                        asset=AssembledLogicalAsset(
                            asset_key="k2",
                            asset_type=LogicalAssetType.MESH,
                            name="cube_mesh",
                            display_path="dir/cube_mesh",
                            source_vpath="a.ab",
                            previewable=False,
                            members=[AssembledMember(object_id=objs[0].id)],
                        ),
                        primary_cab_name=objs[0].cab_name,
                        primary_path_id=objs[0].path_id,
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

        # Standard single-object assets store NULL custom_key/extra_metadata and 0 extra members.
        async with aiosqlite.connect(tmp_path / "ws_staged" / ".uniloom" / "workspace.db") as conn:
            async with conn.execute(
                "SELECT count(*) FROM logical_assets WHERE custom_key IS NOT NULL OR extra_metadata_json IS NOT NULL"
            ) as cur:
                row = await cur.fetchone()
                assert row is not None
                assert row[0] == 0
            async with conn.execute("SELECT count(*) FROM logical_asset_members") as cur:
                row = await cur.fetchone()
                assert row is not None
                assert row[0] == 0


async def test_v2_to_v3_migration_preserves_l1_l2_and_vacuums(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy" / ".uniloom" / "workspace.db"
    db_path.parent.mkdir(parents=True)
    migrations_pkg = resources.files("uniloom_core.storage.migrations")
    async with aiosqlite.connect(db_path, isolation_level=None) as conn:
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);")
        for ver, fname in ((1, "0001_init.sql"), (2, "0002_containers_and_assets.sql")):
            await conn.execute("BEGIN IMMEDIATE")
            for stmt in _split_sql_statements((migrations_pkg / fname).read_text(encoding="utf-8")):
                await conn.execute(stmt)
            await conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, '2026-01-01T00:00:00Z')",
                (ver,),
            )
            await conn.execute("COMMIT")

        await conn.execute(
            "INSERT INTO blobs (sha256, status, size, mount_id, local_path, mtime_ns, created_at, updated_at) "
            "VALUES ('deadbeef', 'local_mounted', 10, 'm1', 'folder_alpha/item.txt', 1, '2026-01-01', '2026-01-01')"
        )
        await conn.execute(
            "INSERT INTO snapshots (id, label, source_type, is_active, indexed_plugin_id, indexed_at, created_at) "
            "VALUES ('snap-v2', 'Legacy', 'local', 1, '', '2026-01-01', '2026-01-01')"
        )
        await conn.execute(
            "INSERT INTO virtual_files "
            "(snapshot_id, path, name, parent_path, entry_type, blob_id, size, layer_priority) "
            "VALUES ('snap-v2', 'folder_alpha/item.txt', 'item.txt', 'folder_alpha', 'file', 1, 10, 0)"
        )
        await conn.execute(
            "INSERT INTO containers (content_sha256, plugin_id, container_type, status, indexed_at) "
            "VALUES ('deadbeef', '', 'raw_file', 'ok', '2026-01-01')"
        )
        await conn.execute("INSERT INTO snapshot_containers VALUES ('snap-v2', 1, 1)")
        await conn.execute(
            "INSERT INTO asset_objects (container_id, cab_name, path_id, class_name, name, byte_size) "
            "VALUES (1, '', 1, 'RawFile', 'item.txt', 10)"
        )
        await conn.execute(
            "INSERT INTO logical_assets "
            "(snapshot_id, plugin_id, asset_key, asset_type, name, display_path, source_vpath) "
            "VALUES ('snap-v2', '', 'obj:folder_alpha/item.txt::1', 'text', "
            "'item.txt', 'folder_alpha/item.txt', 'folder_alpha/item.txt')"
        )

    db = WorkspaceDatabase(db_path)
    await db.initialize()
    try:
        assert await db.get_schema_versions() == [1, 2, 3]
        snaps = await db.list_snapshots()
        assert len(snaps) == 1
        assert snaps[0].id == "snap-v2"
        assert snaps[0].indexed_at is None
        files = await db.list_snapshot_files_for_indexing("snap-v2")
        assert len(files) == 1
        assert files[0].sha256 == "deadbeef"
        assert files[0].vpath == "folder_alpha/item.txt"
    finally:
        await db.close()

    async with aiosqlite.connect(db_path) as conn:
        async with conn.execute("PRAGMA foreign_key_check") as cur:
            assert await cur.fetchall() == []
        async with conn.execute("PRAGMA freelist_count") as cur:
            row = await cur.fetchone()
            assert row is not None
            assert row[0] == 0


async def test_compact_v3_rollback_cache_autoincrement_and_federated_fts(tmp_path: Path) -> None:
    db = WorkspaceDatabase(tmp_path / ".uniloom" / "workspace.db")
    await db.initialize()
    try:
        await db.write_local_snapshot(
            snapshot_id="snap-c",
            label="Compact",
            version_tag=None,
            metadata={},
            blobs=[LocalBlobInput(mount_id="m1", local_path="chararts/shared_tok.ab", size=10, mtime_ns=1)],
            entries=[
                VirtualFileInput(
                    "chararts/shared_tok.ab",
                    "shared_tok.ab",
                    "chararts",
                    VfsEntryType.FILE,
                    10,
                    0,
                    blob_key=("m1", "chararts/shared_tok.ab"),
                ),
            ],
        )
        vf = (await db.list_snapshot_files_for_indexing("snap-c"))[0]

        # 1. Transaction rollback must invalidate in-memory dictionary caches so subsequent writes do not hit FK errors.
        async def _failing_tx() -> None:
            async with db._lock, db._transaction() as conn:
                await db._ensure_dict_ids(conn, "cab_names", db._cab_id_cache, ["cab-rolled-back"])
                await db._ensure_snapshot_key(conn, "snap-c")
                raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            await _failing_tx()

        assert "cab-rolled-back" not in db._cab_id_cache
        assert "snap-c" not in db._snapshot_key_cache

        saved = await db.save_indexed_batch(
            blob_sha256_updates=[(vf.blob_id, "sha-compact")],
            plugin_id=None,
            parsed_items=[
                (
                    "sha-compact",
                    ParsedContainerResult(
                        container_type=ContainerType.UNITY_AB,
                        status=ContainerStatus.OK,
                        objects=[
                            ParsedObjectData(
                                cab_name="cab-rolled-back",
                                path_id=10,
                                class_name="Texture2D",
                                name="shared_tok_tex",
                                metadata={"width": 64, "override_me": "base"},
                            ),
                            ParsedObjectData(
                                cab_name="cab-rolled-back",
                                path_id=11,
                                class_name="Texture2D",
                                name="shared_tok_tex[alpha]",
                            ),
                        ],
                    ),
                )
            ],
        )
        container, objs = saved["sha-compact"]
        rgb_obj, alpha_obj = objs[0], objs[1]

        async def _commit_sample() -> None:
            await db.begin_snapshot_index_staging()
            try:
                await db.stage_snapshot_index_batch(
                    bindings=[(vf.virtual_file_id, container.id)],
                    staged_assets=[
                        # Duplicate equal primary member must be deduplicated, and extra metadata overrides base.
                        StagedLogicalAsset(
                            virtual_file_id=vf.virtual_file_id,
                            asset=AssembledLogicalAsset(
                                asset_key=f"obj:{vf.vpath}:{rgb_obj.cab_name}:{rgb_obj.path_id}",
                                asset_type=LogicalAssetType.IMAGE,
                                name="shared_tok_tex",
                                display_path=f"{vf.vpath}/shared_tok_tex",
                                source_vpath=vf.vpath,
                                preview_mime="image/png",
                                previewable=True,
                                metadata={"override_me": "plugin", "alpha_merged": True},
                                members=[
                                    AssembledMember(object_id=rgb_obj.id, role="primary"),
                                    AssembledMember(object_id=rgb_obj.id, role="primary"),
                                    AssembledMember(object_id=alpha_obj.id, role="alpha"),
                                ],
                            ),
                            primary_object_id=rgb_obj.id,
                            primary_cab_name=rgb_obj.cab_name,
                            primary_path_id=rgb_obj.path_id,
                        ),
                        # Virtual asset without primary_object_id.
                        StagedLogicalAsset(
                            virtual_file_id=vf.virtual_file_id,
                            asset=AssembledLogicalAsset(
                                asset_key="virtual:bundle_summary",
                                asset_type=LogicalAssetType.OTHER,
                                name="bundle_summary",
                                display_path="virtual/bundle_summary",
                                source_vpath=vf.vpath,
                                previewable=False,
                                metadata={"virtual": True},
                                members=[],
                            ),
                        ),
                    ],
                )
                await db.commit_snapshot_index_staging(snapshot_id="snap-c", plugin_id=None)
            finally:
                await db.cleanup_snapshot_index_staging()

        await _commit_sample()
        first_page, first_total = await db.list_logical_assets(
            snapshot_id="snap-c", asset_type=None, query="", offset=0, limit=10
        )
        assert first_total == 2
        first_max_id = max(item.id for item in first_page)

        # 2. Re-indexing the same snapshot must advance logical_assets.id monotonically (no ID reuse).
        await _commit_sample()
        second_page, second_total = await db.list_logical_assets(
            snapshot_id="snap-c", asset_type=None, query="", offset=0, limit=10
        )
        assert second_total == 2
        assert min(item.id for item in second_page) > first_max_id

        # 3. Verify metadata hydration/override, deduplicated primary member, and virtual asset detail.
        img_asset = next(a for a in second_page if a.asset_type == LogicalAssetType.IMAGE)
        assert img_asset.metadata["width"] == 64
        assert img_asset.metadata["override_me"] == "plugin"
        assert img_asset.metadata["alpha_merged"] is True
        assert img_asset.metadata["class_name"] == "Texture2D"
        assert img_asset.metadata["container_type"] == "unity_ab"
        img_detail = await db.get_logical_asset_detail(img_asset.id)
        assert img_detail is not None
        assert [(m.role, m.object.id) for m in img_detail.members] == [("alpha", alpha_obj.id), ("primary", rgb_obj.id)]

        virt_asset = next(a for a in second_page if a.asset_type == LogicalAssetType.OTHER)
        assert virt_asset.asset_key == "virtual:bundle_summary"
        virt_detail = await db.get_logical_asset_detail(virt_asset.id)
        assert virt_detail is not None
        assert virt_detail.members == []

        # 4. Federated FTS5: query matching BOTH name and source_vpath deduplicates via UNION and honors asset_type.
        both_items, both_total = await db.list_logical_assets(
            snapshot_id="snap-c", asset_type=LogicalAssetType.IMAGE, query="shared_tok", offset=0, limit=10
        )
        assert both_total == 1
        assert both_items[0].id == img_asset.id

        # Export query filter via federated FTS5 matches container source_vpath too.
        export_items = await db.list_logical_asset_details_for_export(
            snapshot_id="snap-c", asset_ids=None, asset_type=LogicalAssetType.IMAGE, query="chararts"
        )
        assert [item.id for item in export_items] == [img_asset.id]
    finally:
        await db.close()
