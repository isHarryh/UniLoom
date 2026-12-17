# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Container, native object, dependency graph, and logical asset SQLite operations."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import aiosqlite

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.assets import (
    AssetObjectRecord,
    ContainerRecord,
    ContainerStatus,
    ContainerType,
    LogicalAssetDetail,
    LogicalAssetMemberRecord,
    LogicalAssetRecord,
    LogicalAssetType,
    ObjectClassSummary,
    ObjectDependenciesResult,
    ObjectDependencyEdge,
)
from uniloom_core.plugins.protocols import AssembledLogicalAsset, ParsedContainerResult
from uniloom_core.storage.sql_helpers import (
    count_rows,
    escape_like,
    format_fts_phrase,
    prefixed_columns,
)

_CONTAINER_COLUMNS = "id, content_sha256, plugin_id, container_type, status, error_message, metadata_json, indexed_at"
_ASSET_OBJECT_COLUMNS = (
    "id, container_id, cab_name, path_id, class_name, name, container_path, byte_size, metadata_json"
)
_LOGICAL_ASSET_COLUMNS = (
    "id, snapshot_id, plugin_id, asset_key, asset_type, name, display_path, "
    "source_vpath, preview_mime, previewable, metadata_json"
)


def _chunked[T](items: Sequence[T], size: int = 500) -> Iterator[Sequence[T]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def _plugin_id_to_db(plugin_id: str | None) -> str:
    return plugin_id or ""


def _db_to_plugin_id(raw: Any) -> str | None:
    return str(raw) if raw else None


@dataclass(slots=True)
class SnapshotFileForIndex:
    """Snapshot file entry joined with its local blob metadata for indexing."""

    virtual_file_id: int
    vpath: str
    blob_id: int
    mount_id: str | None
    local_path: str | None
    size: int
    mtime_ns: int | None
    sha256: str | None


class AssetRepositoryMixin:
    """Mixin implementing container, object, dependency, and logical asset queries."""

    _lock: asyncio.Lock

    def _require_conn(self) -> aiosqlite.Connection:
        raise NotImplementedError

    def _transaction(self) -> AbstractAsyncContextManager[aiosqlite.Connection]:
        raise NotImplementedError

    async def list_snapshot_files_for_indexing(self, snapshot_id: str) -> list[SnapshotFileForIndex]:
        """Returns all file entries and local blob metadata for a snapshot."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                """
                SELECT
                    vf.id AS virtual_file_id,
                    vf.path AS vpath,
                    b.id AS blob_id,
                    b.mount_id,
                    b.local_path,
                    b.size,
                    b.mtime_ns,
                    b.sha256
                FROM virtual_files vf
                JOIN blobs b ON b.id = vf.blob_id
                WHERE vf.snapshot_id = ? AND vf.entry_type = 'file' AND vf.blob_id IS NOT NULL
                ORDER BY vf.path ASC
                """,
                (snapshot_id,),
            ) as cur:
                rows = await cur.fetchall()
            return [
                SnapshotFileForIndex(
                    virtual_file_id=int(row["virtual_file_id"]),
                    vpath=str(row["vpath"]),
                    blob_id=int(row["blob_id"]),
                    mount_id=str(row["mount_id"]) if row["mount_id"] is not None else None,
                    local_path=str(row["local_path"]) if row["local_path"] is not None else None,
                    size=int(row["size"]),
                    mtime_ns=int(row["mtime_ns"]) if row["mtime_ns"] is not None else None,
                    sha256=str(row["sha256"]) if row["sha256"] is not None else None,
                )
                for row in rows
            ]

    async def get_container_by_hash(
        self,
        content_sha256: str,
        plugin_id: str | None,
    ) -> tuple[ContainerRecord, list[AssetObjectRecord]] | None:
        """Fetches an already indexed container and its objects by content hash and plugin ID."""
        async with self._lock:
            conn = self._require_conn()
            return await self._fetch_container_by_hash(conn, content_sha256, plugin_id)

    async def save_indexed_batch(
        self,
        *,
        blob_sha256_updates: list[tuple[int, str]],
        plugin_id: str | None,
        parsed_items: list[tuple[str, ParsedContainerResult]],
    ) -> dict[str, tuple[ContainerRecord, list[AssetObjectRecord]]]:
        """Atomically persists computed blob hashes and parsed containers for one indexing batch."""
        now_iso = datetime.now(UTC).isoformat()
        db_plugin_id = _plugin_id_to_db(plugin_id)
        saved: dict[str, tuple[ContainerRecord, list[AssetObjectRecord]]] = {}
        async with self._lock, self._transaction() as conn:
            if blob_sha256_updates:
                await conn.executemany(
                    "UPDATE blobs SET sha256 = ?, updated_at = ? WHERE id = ?",
                    [(sha, now_iso, blob_id) for blob_id, sha in blob_sha256_updates],
                )
            for content_sha256, parsed in parsed_items:
                if content_sha256 in saved:
                    continue
                existing = await self._fetch_container_by_hash(conn, content_sha256, plugin_id)
                if existing is not None:
                    saved[content_sha256] = existing
                else:
                    saved[content_sha256] = await self._insert_parsed_container(
                        conn, content_sha256, db_plugin_id, parsed, indexed_at=now_iso
                    )
        return saved

    async def _insert_parsed_container(
        self,
        conn: aiosqlite.Connection,
        content_sha256: str,
        db_plugin_id: str,
        parsed: ParsedContainerResult,
        *,
        indexed_at: str | None = None,
    ) -> tuple[ContainerRecord, list[AssetObjectRecord]]:
        now_iso = indexed_at or datetime.now(UTC).isoformat()
        async with conn.execute(
            f"""
            INSERT INTO containers (
                content_sha256, plugin_id, container_type, status,
                error_message, metadata_json, indexed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            RETURNING {_CONTAINER_COLUMNS}
            """,
            (
                content_sha256,
                db_plugin_id,
                parsed.container_type.value,
                parsed.status.value,
                parsed.error_message,
                json.dumps(parsed.metadata, ensure_ascii=False),
                now_iso,
            ),
        ) as cur:
            row = await cur.fetchone()
        assert row is not None
        container = self._row_to_container(row)

        if not parsed.objects:
            return container, []

        await conn.executemany(
            """
            INSERT INTO asset_objects (
                container_id, cab_name, path_id, class_name, name,
                container_path, byte_size, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (container_id, cab_name, path_id) DO NOTHING
            """,
            [
                (
                    container.id,
                    item.cab_name,
                    item.path_id,
                    item.class_name,
                    item.name,
                    item.container_path,
                    item.byte_size,
                    json.dumps(item.metadata, ensure_ascii=False),
                )
                for item in parsed.objects
            ],
        )

        objects = await self._fetch_container_objects(conn, container.id)
        obj_id_map = {(obj.cab_name, obj.path_id): obj.id for obj in objects}
        dep_rows = [
            (source_id, dep.target_cab_name, dep.target_path_id, dep.relation)
            for dep in parsed.dependencies
            if (source_id := obj_id_map.get((dep.source_cab_name, dep.source_path_id))) is not None
        ]
        if dep_rows:
            await conn.executemany(
                """
                INSERT INTO asset_dependencies (
                    source_object_id, target_cab_name, target_path_id, relation
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT (source_object_id, target_cab_name, target_path_id, relation) DO NOTHING
                """,
                dep_rows,
            )

        container.object_count = len(objects)
        return container, objects

    async def begin_snapshot_index_staging(self) -> None:
        """Initializes connection-local TEMP staging tables for batched snapshot indexing."""
        async with self._lock, self._transaction() as conn:
            await self._drop_staging_tables(conn)
            await conn.execute(
                """
                CREATE TEMP TABLE _staging_snapshot_containers (
                    virtual_file_id INTEGER NOT NULL,
                    container_id INTEGER NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TEMP TABLE _staging_logical_assets (
                    batch_seq INTEGER PRIMARY KEY,
                    asset_key TEXT NOT NULL,
                    asset_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    display_path TEXT NOT NULL,
                    source_vpath TEXT NOT NULL,
                    preview_mime TEXT,
                    previewable INTEGER NOT NULL,
                    metadata_json TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TEMP TABLE _staging_logical_asset_members (
                    batch_seq INTEGER NOT NULL,
                    object_id INTEGER NOT NULL,
                    role TEXT NOT NULL
                )
                """
            )

    async def stage_snapshot_index_batch(
        self,
        *,
        bindings: Sequence[tuple[int, int]],
        logical_assets: Sequence[AssembledLogicalAsset],
    ) -> None:
        """Appends one batch of container bindings and assembled logical assets to TEMP staging tables."""
        if not bindings and not logical_assets:
            return
        async with self._lock, self._transaction() as conn:
            if bindings:
                await conn.executemany(
                    """
                    INSERT INTO temp._staging_snapshot_containers (virtual_file_id, container_id)
                    VALUES (?, ?)
                    """,
                    bindings,
                )
            if not logical_assets:
                return

            async with conn.execute("SELECT COALESCE(MAX(batch_seq), 0) FROM temp._staging_logical_assets") as cur:
                row = await cur.fetchone()
            base_seq = int(row[0]) if row is not None else 0

            await conn.executemany(
                """
                INSERT INTO temp._staging_logical_assets (
                    batch_seq, asset_key, asset_type, name,
                    display_path, source_vpath, preview_mime, previewable, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        base_seq + idx,
                        asset.asset_key,
                        asset.asset_type.value,
                        asset.name,
                        asset.display_path,
                        asset.source_vpath,
                        asset.preview_mime,
                        1 if asset.previewable else 0,
                        json.dumps(asset.metadata, ensure_ascii=False),
                    )
                    for idx, asset in enumerate(logical_assets, start=1)
                ),
            )

            await conn.executemany(
                """
                INSERT INTO temp._staging_logical_asset_members (batch_seq, object_id, role)
                VALUES (?, ?, ?)
                """,
                (
                    (base_seq + idx, member.object_id, member.role)
                    for idx, asset in enumerate(logical_assets, start=1)
                    for member in asset.members
                ),
            )

    async def commit_snapshot_index_staging(
        self,
        *,
        snapshot_id: str,
        plugin_id: str | None,
    ) -> None:
        """Atomically replaces a snapshot's container bindings and logical assets from TEMP staging tables."""
        db_plugin_id = _plugin_id_to_db(plugin_id)
        now_iso = datetime.now(UTC).isoformat()
        async with self._lock, self._transaction() as conn:
            await conn.execute("DELETE FROM snapshot_containers WHERE snapshot_id = ?", (snapshot_id,))
            await conn.execute("DELETE FROM logical_assets WHERE snapshot_id = ?", (snapshot_id,))
            await conn.execute(
                "UPDATE snapshots SET indexed_plugin_id = ?, indexed_at = ? WHERE id = ?",
                (db_plugin_id, now_iso, snapshot_id),
            )
            await conn.execute(
                """
                INSERT INTO snapshot_containers (snapshot_id, virtual_file_id, container_id)
                SELECT ?, virtual_file_id, container_id
                FROM temp._staging_snapshot_containers
                """,
                (snapshot_id,),
            )
            await conn.execute(
                """
                INSERT INTO logical_assets (
                    snapshot_id, plugin_id, asset_key, asset_type, name,
                    display_path, source_vpath, preview_mime, previewable, metadata_json
                )
                SELECT
                    ?, ?, asset_key, asset_type, name,
                    display_path, source_vpath, preview_mime, previewable, metadata_json
                FROM temp._staging_logical_assets
                ORDER BY batch_seq ASC
                """,
                (snapshot_id, db_plugin_id),
            )
            await conn.execute(
                """
                INSERT INTO logical_asset_members (logical_asset_id, object_id, role)
                SELECT la.id, m.object_id, m.role
                FROM temp._staging_logical_asset_members m
                JOIN temp._staging_logical_assets s ON s.batch_seq = m.batch_seq
                JOIN logical_assets la ON la.asset_key = s.asset_key
                WHERE la.snapshot_id = ?
                ON CONFLICT (logical_asset_id, object_id, role) DO NOTHING
                """,
                (snapshot_id,),
            )

    async def cleanup_snapshot_index_staging(self) -> None:
        """Drops connection-local TEMP staging tables if present."""
        async with self._lock:
            try:
                conn = self._require_conn()
            except UniLoomError:
                return
            await self._drop_staging_tables(conn)

    @staticmethod
    async def _drop_staging_tables(conn: aiosqlite.Connection) -> None:
        await conn.execute("DROP TABLE IF EXISTS temp._staging_logical_asset_members")
        await conn.execute("DROP TABLE IF EXISTS temp._staging_logical_assets")
        await conn.execute("DROP TABLE IF EXISTS temp._staging_snapshot_containers")

    async def list_containers(
        self,
        *,
        snapshot_id: str,
        status: ContainerStatus | None,
        container_type: ContainerType | None,
        query: str = "",
        offset: int,
        limit: int,
    ) -> tuple[list[ContainerRecord], int]:
        """Lists indexed containers bound to a snapshot with pagination."""
        clauses = ["sc.snapshot_id = ?"]
        params: list[Any] = [snapshot_id]
        if status is not None:
            clauses.append("c.status = ?")
            params.append(status.value)
        if container_type is not None:
            clauses.append("c.container_type = ?")
            params.append(container_type.value)
        if query:
            clauses.append("vf.path LIKE ? ESCAPE '\\'")
            params.append(f"%{escape_like(query)}%")
        where_sql = " AND ".join(clauses)
        from_sql = (
            "snapshot_containers sc "
            "JOIN virtual_files vf ON vf.id = sc.virtual_file_id "
            "JOIN containers c ON c.id = sc.container_id"
        )

        async with self._lock:
            conn = self._require_conn()
            total = await count_rows(conn, from_sql, where_sql, params)
            if total == 0:
                return [], 0

            cols = prefixed_columns(_CONTAINER_COLUMNS, "c.")
            async with conn.execute(
                f"""
                SELECT
                    {cols},
                    sc.virtual_file_id, vf.path AS vpath,
                    (SELECT COUNT(*) FROM asset_objects ao WHERE ao.container_id = c.id) AS object_count
                FROM {from_sql}
                WHERE {where_sql}
                ORDER BY vf.path ASC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_container(r) for r in rows], total

    async def list_asset_object_classes(
        self,
        *,
        snapshot_id: str,
        container_id: int | None = None,
    ) -> list[ObjectClassSummary]:
        """Lists distinct native object class names with counts in a snapshot or container."""
        clauses: list[str] = []
        params: list[Any] = [snapshot_id]
        if container_id is not None:
            clauses.append("ao.container_id = ?")
            params.append(container_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                f"""
                SELECT ao.class_name, COUNT(*) AS count
                FROM (SELECT DISTINCT container_id FROM snapshot_containers WHERE snapshot_id = ?) sc
                JOIN asset_objects ao ON ao.container_id = sc.container_id
                {where_sql}
                GROUP BY ao.class_name
                ORDER BY count DESC, ao.class_name ASC
                """,
                params,
            ) as cur:
                rows = await cur.fetchall()
            return [ObjectClassSummary(class_name=str(r["class_name"]), count=int(r["count"])) for r in rows]

    async def list_asset_objects(
        self,
        *,
        snapshot_id: str,
        container_id: int | None,
        class_name: str | None,
        query: str,
        offset: int,
        limit: int,
    ) -> tuple[list[AssetObjectRecord], int]:
        """Lists deduplicated native objects belonging to indexed containers in a snapshot."""
        clauses: list[str] = []
        filter_params: list[Any] = []
        if container_id is not None:
            clauses.append("ao.container_id = ?")
            filter_params.append(container_id)
        if class_name is not None:
            clauses.append("ao.class_name = ?")
            filter_params.append(class_name)
        if query:
            pattern = f"%{escape_like(query)}%"
            clauses.append("(ao.name LIKE ? ESCAPE '\\' OR COALESCE(ao.container_path, '') LIKE ? ESCAPE '\\')")
            filter_params.extend([pattern, pattern])
        where_sql = " AND ".join(clauses) or "1 = 1"

        async with self._lock:
            conn = self._require_conn()
            total = await count_rows(
                conn,
                "(SELECT DISTINCT container_id FROM snapshot_containers WHERE snapshot_id = ?) sc "
                "JOIN asset_objects ao ON ao.container_id = sc.container_id",
                where_sql,
                (snapshot_id, *filter_params),
            )
            if total == 0:
                return [], 0

            cols = prefixed_columns(_ASSET_OBJECT_COLUMNS, "ao.")
            async with conn.execute(
                f"""
                SELECT {cols}, sc.source_vpath
                FROM (
                    SELECT sc_inner.container_id, MIN(vf.path) AS source_vpath
                    FROM snapshot_containers sc_inner
                    JOIN virtual_files vf ON vf.id = sc_inner.virtual_file_id
                    WHERE sc_inner.snapshot_id = ?
                    GROUP BY sc_inner.container_id
                ) sc
                JOIN asset_objects ao ON ao.container_id = sc.container_id
                WHERE {where_sql}
                ORDER BY sc.source_vpath ASC, ao.id ASC
                LIMIT ? OFFSET ?
                """,
                (snapshot_id, *filter_params, limit, offset),
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_asset_object(r) for r in rows], total

    async def get_object_dependencies(
        self,
        *,
        snapshot_id: str,
        object_id: int,
    ) -> ObjectDependenciesResult:
        """Returns outgoing and incoming technical dependency edges resolved within a snapshot."""
        async with self._lock:
            conn = self._require_conn()
            obj_cols = prefixed_columns(_ASSET_OBJECT_COLUMNS, "ao.")
            async with conn.execute(
                f"""
                SELECT {obj_cols}, vf.path AS source_vpath
                FROM asset_objects ao
                JOIN snapshot_containers sc ON sc.container_id = ao.container_id AND sc.snapshot_id = ?
                JOIN virtual_files vf ON vf.id = sc.virtual_file_id
                WHERE ao.id = ?
                ORDER BY vf.path ASC
                LIMIT 1
                """,
                (snapshot_id, object_id),
            ) as cur:
                obj_row = await cur.fetchone()

            if obj_row is None:
                raise UniLoomError(
                    ErrorCode.OBJECT_NOT_FOUND,
                    f"Asset object {object_id} not found in snapshot '{snapshot_id}'",
                    details={"object_id": object_id, "snapshot_id": snapshot_id},
                )

            obj = self._row_to_asset_object(obj_row)

            async with conn.execute(
                """
                SELECT
                    d.source_object_id,
                    d.target_cab_name,
                    d.target_path_id,
                    d.relation,
                    t_ao.id AS resolved_target_object_id,
                    t_ao.name AS target_name,
                    t_ao.class_name AS target_class_name,
                    (
                        SELECT MIN(vf2.path)
                        FROM snapshot_containers sc2
                        JOIN virtual_files vf2 ON vf2.id = sc2.virtual_file_id
                        WHERE sc2.snapshot_id = ? AND sc2.container_id = t_ao.container_id
                    ) AS target_vpath
                FROM asset_dependencies d
                LEFT JOIN asset_objects t_ao
                    ON t_ao.id = (
                        SELECT ao_cand.id
                        FROM asset_objects ao_cand
                        WHERE ao_cand.cab_name = d.target_cab_name
                            AND ao_cand.path_id = d.target_path_id
                            AND EXISTS (
                                SELECT 1
                                FROM snapshot_containers sc_chk
                                WHERE sc_chk.snapshot_id = ? AND sc_chk.container_id = ao_cand.container_id
                            )
                        ORDER BY (ao_cand.container_id = ?) DESC, ao_cand.id ASC
                        LIMIT 1
                    )
                WHERE d.source_object_id = ?
                ORDER BY d.id ASC
                """,
                (snapshot_id, snapshot_id, obj.container_id, object_id),
            ) as cur:
                outgoing = [
                    ObjectDependencyEdge(
                        source_object_id=obj.id,
                        source_name=obj.name,
                        source_class_name=obj.class_name,
                        source_vpath=obj.source_vpath,
                        target_cab_name=str(row["target_cab_name"]),
                        target_path_id=int(row["target_path_id"]),
                        relation=str(row["relation"]),
                        resolved_target_object_id=(
                            int(row["resolved_target_object_id"])
                            if row["resolved_target_object_id"] is not None
                            else None
                        ),
                        target_name=str(row["target_name"]) if row["target_name"] is not None else None,
                        target_class_name=(
                            str(row["target_class_name"]) if row["target_class_name"] is not None else None
                        ),
                        target_vpath=str(row["target_vpath"]) if row["target_vpath"] is not None else None,
                    )
                    for row in await cur.fetchall()
                ]

            async with conn.execute(
                """
                SELECT
                    d.source_object_id,
                    s_ao.name AS source_name,
                    s_ao.class_name AS source_class_name,
                    MIN(s_vf.path) AS source_vpath,
                    d.target_cab_name,
                    d.target_path_id,
                    d.relation
                FROM asset_dependencies d
                JOIN asset_objects s_ao ON s_ao.id = d.source_object_id
                JOIN snapshot_containers s_sc ON s_sc.container_id = s_ao.container_id AND s_sc.snapshot_id = ?
                JOIN virtual_files s_vf ON s_vf.id = s_sc.virtual_file_id
                WHERE d.target_cab_name = ?
                    AND d.target_path_id = ?
                    AND (s_ao.cab_name != d.target_cab_name OR s_ao.container_id = ?)
                GROUP BY d.id
                ORDER BY d.id ASC
                """,
                (snapshot_id, obj.cab_name, obj.path_id, obj.container_id),
            ) as cur:
                incoming = [
                    ObjectDependencyEdge(
                        source_object_id=int(row["source_object_id"]),
                        source_name=str(row["source_name"]),
                        source_class_name=str(row["source_class_name"]),
                        source_vpath=str(row["source_vpath"]),
                        target_cab_name=str(row["target_cab_name"]),
                        target_path_id=int(row["target_path_id"]),
                        relation=str(row["relation"]),
                        resolved_target_object_id=obj.id,
                        target_name=obj.name,
                        target_class_name=obj.class_name,
                        target_vpath=obj.source_vpath,
                    )
                    for row in await cur.fetchall()
                ]

            return ObjectDependenciesResult(object=obj, outgoing=outgoing, incoming=incoming)

    def _build_logical_assets_query(
        self,
        *,
        snapshot_id: str,
        asset_type: LogicalAssetType | None,
        query: str,
    ) -> tuple[str, str, str, list[Any]] | None:
        use_fts = len(query) >= 3
        alias = "la." if use_fts else ""
        from_sql = (
            "logical_assets_fts JOIN logical_assets la ON la.id = logical_assets_fts.rowid"
            if use_fts
            else "logical_assets"
        )
        clauses = [f"{alias}snapshot_id = ?"]
        params: list[Any] = [snapshot_id]

        if use_fts:
            fts_expr = format_fts_phrase(query)
            if fts_expr is None:
                return None
            clauses.append("logical_assets_fts MATCH ?")
            params.append(fts_expr)
        elif query:
            pattern = f"%{escape_like(query)}%"
            clauses.append(
                "(name LIKE ? ESCAPE '\\' OR display_path LIKE ? ESCAPE '\\' OR source_vpath LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])

        if asset_type is not None:
            clauses.append(f"{alias}asset_type = ?")
            params.append(asset_type.value)

        return from_sql, " AND ".join(clauses), alias, params

    async def list_logical_assets(
        self,
        *,
        snapshot_id: str,
        asset_type: LogicalAssetType | None,
        query: str,
        offset: int,
        limit: int,
    ) -> tuple[list[LogicalAssetRecord], int]:
        """Lists or searches snapshot logical assets with FTS5 trigram and LIKE fallback."""
        built = self._build_logical_assets_query(
            snapshot_id=snapshot_id,
            asset_type=asset_type,
            query=query,
        )
        if built is None:
            return [], 0
        from_sql, where_sql, alias, params = built

        async with self._lock:
            conn = self._require_conn()
            total = await count_rows(conn, from_sql, where_sql, params)
            if total == 0:
                return [], 0

            cols = prefixed_columns(_LOGICAL_ASSET_COLUMNS, alias)
            async with conn.execute(
                f"""
                SELECT {cols}
                FROM {from_sql}
                WHERE {where_sql}
                ORDER BY {alias}asset_type ASC, {alias}display_path ASC, {alias}id ASC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_logical_asset(r) for r in rows], total

    async def get_logical_asset_detail(self, asset_id: int) -> LogicalAssetDetail | None:
        """Fetches a single logical asset along with its member native objects."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                f"SELECT {_LOGICAL_ASSET_COLUMNS} FROM logical_assets WHERE id = ?",
                (asset_id,),
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                return None

            members_map = await self._fetch_members_batch(conn, {asset_id: str(row["source_vpath"])})
            return self._row_to_logical_asset_detail(row, members_map.get(asset_id, []))

    async def list_logical_asset_details_for_export(
        self,
        *,
        snapshot_id: str,
        asset_ids: list[int] | None,
        asset_type: LogicalAssetType | None,
        query: str,
    ) -> list[LogicalAssetDetail]:
        """Batch-loads matching logical asset details and members under a single lock."""
        async with self._lock:
            conn = self._require_conn()
            rows: list[aiosqlite.Row] = []
            if asset_ids is not None:
                if not asset_ids:
                    return []
                row_by_id: dict[int, aiosqlite.Row] = {}
                for batch in _chunked(asset_ids):
                    placeholders = ",".join("?" for _ in batch)
                    async with conn.execute(
                        f"SELECT {_LOGICAL_ASSET_COLUMNS} FROM logical_assets "
                        f"WHERE snapshot_id = ? AND id IN ({placeholders})",
                        (snapshot_id, *batch),
                    ) as cur:
                        for r in await cur.fetchall():
                            row_by_id[int(r["id"])] = r
                for aid in asset_ids:
                    matched = row_by_id.get(aid)
                    if matched is None:
                        raise UniLoomError(
                            ErrorCode.ASSET_NOT_FOUND,
                            f"Logical asset {aid} not found in snapshot '{snapshot_id}'",
                            details={"asset_id": aid, "snapshot_id": snapshot_id},
                        )
                    rows.append(matched)
            else:
                built = self._build_logical_assets_query(
                    snapshot_id=snapshot_id,
                    asset_type=asset_type,
                    query=query,
                )
                if built is None:
                    return []
                from_sql, where_sql, alias, params = built
                cols = prefixed_columns(_LOGICAL_ASSET_COLUMNS, alias)
                async with conn.execute(
                    f"""
                    SELECT {cols}
                    FROM {from_sql}
                    WHERE {where_sql}
                    ORDER BY {alias}asset_type ASC, {alias}display_path ASC, {alias}id ASC
                    """,
                    params,
                ) as cur:
                    rows = list(await cur.fetchall())

            if not rows:
                return []

            vpath_by_id = {int(r["id"]): str(r["source_vpath"]) for r in rows}
            members_map = await self._fetch_members_batch(conn, vpath_by_id)
            return [self._row_to_logical_asset_detail(r, members_map.get(int(r["id"]), [])) for r in rows]

    async def get_snapshot_file_location(self, snapshot_id: str, vpath: str) -> tuple[str, str] | None:
        """Resolves `(mount_id, local_path)` for a file path inside a snapshot."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                """
                SELECT b.mount_id, b.local_path
                FROM virtual_files vf
                JOIN blobs b ON b.id = vf.blob_id
                WHERE vf.snapshot_id = ? AND vf.path = ? AND vf.entry_type = 'file'
                LIMIT 1
                """,
                (snapshot_id, vpath),
            ) as cur:
                row = await cur.fetchone()
            if row is None or row["mount_id"] is None or row["local_path"] is None:
                return None
            return str(row["mount_id"]), str(row["local_path"])

    async def _fetch_container_by_hash(
        self,
        conn: aiosqlite.Connection,
        content_sha256: str,
        plugin_id: str | None,
    ) -> tuple[ContainerRecord, list[AssetObjectRecord]] | None:
        async with conn.execute(
            f"SELECT {_CONTAINER_COLUMNS} FROM containers WHERE content_sha256 = ? AND plugin_id = ?",
            (content_sha256, _plugin_id_to_db(plugin_id)),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        container = self._row_to_container(row)
        objects = await self._fetch_container_objects(conn, container.id)
        container.object_count = len(objects)
        return container, objects

    async def _fetch_container_objects(
        self,
        conn: aiosqlite.Connection,
        container_id: int,
    ) -> list[AssetObjectRecord]:
        async with conn.execute(
            f"SELECT {_ASSET_OBJECT_COLUMNS} FROM asset_objects WHERE container_id = ? ORDER BY id ASC",
            (container_id,),
        ) as cur:
            return [self._row_to_asset_object(r) for r in await cur.fetchall()]

    async def _fetch_members_batch(
        self,
        conn: aiosqlite.Connection,
        vpath_by_id: dict[int, str],
    ) -> dict[int, list[LogicalAssetMemberRecord]]:
        grouped: dict[int, list[LogicalAssetMemberRecord]] = defaultdict(list)
        obj_cols = prefixed_columns(_ASSET_OBJECT_COLUMNS, "ao.")
        for batch in _chunked(list(vpath_by_id)):
            placeholders = ",".join("?" for _ in batch)
            async with conn.execute(
                f"""
                SELECT m.logical_asset_id, m.role, {obj_cols}
                FROM logical_asset_members m
                JOIN asset_objects ao ON ao.id = m.object_id
                WHERE m.logical_asset_id IN ({placeholders})
                ORDER BY m.logical_asset_id ASC, m.role ASC, ao.id ASC
                """,
                batch,
            ) as cur:
                for mrow in await cur.fetchall():
                    aid = int(mrow["logical_asset_id"])
                    grouped[aid].append(
                        LogicalAssetMemberRecord(
                            role=str(mrow["role"]),
                            object=self._row_to_asset_object(mrow, source_vpath=vpath_by_id.get(aid)),
                        )
                    )
        return grouped

    @staticmethod
    def _row_to_container(row: aiosqlite.Row) -> ContainerRecord:
        keys = row.keys()
        return ContainerRecord(
            id=int(row["id"]),
            content_sha256=str(row["content_sha256"]),
            plugin_id=_db_to_plugin_id(row["plugin_id"]),
            container_type=ContainerType(row["container_type"]),
            status=ContainerStatus(row["status"]),
            error_message=str(row["error_message"]) if row["error_message"] is not None else None,
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            indexed_at=datetime.fromisoformat(row["indexed_at"]),
            virtual_file_id=(
                int(row["virtual_file_id"])
                if "virtual_file_id" in keys and row["virtual_file_id"] is not None
                else None
            ),
            vpath=str(row["vpath"]) if "vpath" in keys and row["vpath"] is not None else None,
            object_count=int(row["object_count"]) if "object_count" in keys else 0,
        )

    @staticmethod
    def _row_to_asset_object(row: aiosqlite.Row, *, source_vpath: str | None = None) -> AssetObjectRecord:
        keys = row.keys()
        resolved_vpath = (
            str(row["source_vpath"]) if "source_vpath" in keys and row["source_vpath"] is not None else source_vpath
        )
        return AssetObjectRecord(
            id=int(row["id"]),
            container_id=int(row["container_id"]),
            cab_name=str(row["cab_name"]),
            path_id=int(row["path_id"]),
            class_name=str(row["class_name"]),
            name=str(row["name"]),
            container_path=str(row["container_path"]) if row["container_path"] is not None else None,
            byte_size=int(row["byte_size"]),
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            source_vpath=resolved_vpath,
        )

    @staticmethod
    def _row_to_logical_asset(row: aiosqlite.Row) -> LogicalAssetRecord:
        return LogicalAssetRecord(
            id=int(row["id"]),
            snapshot_id=str(row["snapshot_id"]),
            plugin_id=_db_to_plugin_id(row["plugin_id"]),
            asset_key=str(row["asset_key"]),
            asset_type=LogicalAssetType(row["asset_type"]),
            name=str(row["name"]),
            display_path=str(row["display_path"]),
            source_vpath=str(row["source_vpath"]),
            preview_mime=str(row["preview_mime"]) if row["preview_mime"] is not None else None,
            previewable=bool(row["previewable"]),
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
        )

    @classmethod
    def _row_to_logical_asset_detail(
        cls,
        row: aiosqlite.Row,
        members: list[LogicalAssetMemberRecord],
    ) -> LogicalAssetDetail:
        base = cls._row_to_logical_asset(row)
        return LogicalAssetDetail(**base.model_dump(), members=members)
