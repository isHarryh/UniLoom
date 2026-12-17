# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Async SQLite storage adapter for workspace migrations, snapshots, VFS, and assets."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import aiosqlite
from loguru import logger

from uniloom_core.errors import ErrorCode, UniLoomError
from uniloom_core.models.domain import (
    BlobStatus,
    SnapshotRecord,
    SnapshotSourceType,
    VfsEntryType,
)
from uniloom_core.models.vfs import VfsNodeItem, VfsSearchField, VfsTreeNode
from uniloom_core.storage.asset_repo import AssetRepositoryMixin, SnapshotFileForIndex
from uniloom_core.storage.sql_helpers import (
    count_rows,
    escape_like,
    format_fts_phrase,
    prefixed_columns,
)

_SNAPSHOT_COLUMNS = (
    "id, label, source_type, version_tag, is_active, metadata_json, created_at, indexed_plugin_id, indexed_at"
)
_VFS_NODE_COLUMNS = "id, snapshot_id, name, path, parent_path, entry_type, size, blob_id, layer_priority"
_VFS_SEARCH_COLUMNS: dict[VfsSearchField, str] = {
    VfsSearchField.NAME: "name",
    VfsSearchField.PATH: "path",
}


def _split_sql_statements(sql_script: str) -> list[str]:
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql_script.splitlines(keepends=True):
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith("--")):
            continue
        buffer.append(line)
        candidate = "".join(buffer)
        if sqlite3.complete_statement(candidate):
            stmt = candidate.strip()
            if stmt:
                statements.append(stmt)
            buffer.clear()
    remainder = "".join(buffer).strip()
    if remainder:
        statements.append(remainder)
    return statements


@dataclass(slots=True)
class LocalBlobInput:
    """Intermediate payload for upserting a locally mounted blob."""

    mount_id: str
    local_path: str
    size: int
    mtime_ns: int


@dataclass(slots=True)
class VirtualFileInput:
    """Intermediate payload for inserting a virtual file or folder."""

    path: str
    name: str
    parent_path: str | None
    entry_type: VfsEntryType
    size: int
    layer_priority: int
    blob_key: tuple[str, str] | None = None
    metadata_json: str = "{}"


class WorkspaceDatabase(AssetRepositoryMixin):
    """Manages an async SQLite connection, migrations, snapshots, VFS, and asset queries."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()
        self._cab_id_cache: dict[str, int] = {}
        self._class_id_cache: dict[str, int] = {}
        self._relation_id_cache: dict[str, int] = {}
        self._snapshot_key_cache: dict[str, int] = {}

    @property
    def db_path(self) -> Path:
        """Returns the SQLite database file path."""
        return self._db_path

    async def initialize(self) -> None:
        """Opens the SQLite connection, applies pragmas, and runs pending migrations."""
        async with self._lock:
            if self._conn is not None:
                return

            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self._db_path, isolation_level=None)
            try:
                conn.row_factory = aiosqlite.Row
                await conn.execute("PRAGMA foreign_keys = ON;")
                await conn.execute("PRAGMA journal_mode = WAL;")
                await conn.execute("PRAGMA synchronous = NORMAL;")
                self._conn = conn
                await self._apply_migrations()
            except BaseException:
                self._conn = None
                await conn.close()
                raise

            logger.info("Initialized workspace database at {}", self._db_path)

    def _clear_id_caches(self) -> None:
        self._cab_id_cache.clear()
        self._class_id_cache.clear()
        self._relation_id_cache.clear()
        self._snapshot_key_cache.clear()

    async def close(self) -> None:
        """Closes the underlying SQLite connection if open."""
        async with self._lock:
            if self._conn is not None:
                await self._conn.close()
                self._conn = None
                self._clear_id_caches()
                logger.info("Closed workspace database at {}", self._db_path)

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise UniLoomError(ErrorCode.INTERNAL_ERROR, "Workspace database is not initialized")
        return self._conn

    @asynccontextmanager
    async def _transaction(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        conn = self._require_conn()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                await conn.execute("ROLLBACK")
            self._clear_id_caches()
            raise
        else:
            await conn.execute("COMMIT")

    async def _apply_migrations(self) -> None:
        conn = self._require_conn()
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
            """
        )

        async with conn.execute("SELECT version FROM schema_migrations") as cur:
            applied = {int(row["version"]) for row in await cur.fetchall()}

        migrations_pkg = resources.files("uniloom_core.storage.migrations")
        sql_files = sorted(
            (entry for entry in migrations_pkg.iterdir() if entry.name.endswith(".sql")),
            key=lambda item: int(item.name.split("_", 1)[0]),
        )

        applied_any = False
        for sql_file in sql_files:
            version = int(sql_file.name.split("_", 1)[0])
            if version in applied:
                continue

            statements = _split_sql_statements(sql_file.read_text(encoding="utf-8"))
            async with self._transaction() as tx_conn:
                for stmt in statements:
                    await tx_conn.execute(stmt)
                await tx_conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, datetime.now(UTC).isoformat()),
                )
            applied_any = True
            logger.debug("Applied migration {} to {}", sql_file.name, self._db_path)

        if applied_any:
            async with conn.execute("PRAGMA freelist_count") as cur:
                row = await cur.fetchone()
            freelist = int(row[0]) if row is not None else 0
            if freelist > 0:
                logger.info("Reclaiming {} freed page(s) via VACUUM on {}", freelist, self._db_path)
                await conn.execute("VACUUM")
                await conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    async def get_schema_versions(self) -> list[int]:
        """Returns applied migration versions in ascending order."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC") as cur:
                return [int(row["version"]) for row in await cur.fetchall()]

    async def list_snapshots(self) -> list[SnapshotRecord]:
        """Lists all snapshots ordered from newest to oldest."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                f"SELECT {_SNAPSHOT_COLUMNS} FROM snapshots ORDER BY created_at DESC, id DESC"
            ) as cur:
                return [self._row_to_snapshot(row) for row in await cur.fetchall()]

    async def get_snapshot(self, snapshot_id: str) -> SnapshotRecord | None:
        """Gets a single snapshot by ID."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                f"SELECT {_SNAPSHOT_COLUMNS} FROM snapshots WHERE id = ?",
                (snapshot_id,),
            ) as cur:
                row = await cur.fetchone()
            return self._row_to_snapshot(row) if row is not None else None

    async def get_active_snapshot(self) -> SnapshotRecord | None:
        """Returns the currently active snapshot, if any."""
        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(f"SELECT {_SNAPSHOT_COLUMNS} FROM snapshots WHERE is_active = 1") as cur:
                row = await cur.fetchone()
            return self._row_to_snapshot(row) if row is not None else None

    async def resolve_snapshot_id(self, requested_id: str | None, *, workspace_id: str) -> str:
        """Validates an explicit snapshot ID or resolves the currently active snapshot."""
        if requested_id is not None:
            snapshot = await self.get_snapshot(requested_id)
            if snapshot is None:
                raise UniLoomError(
                    ErrorCode.SNAPSHOT_NOT_FOUND,
                    f"Snapshot not found: {requested_id}",
                    details={"snapshot_id": requested_id},
                )
            return snapshot.id

        active = await self.get_active_snapshot()
        if active is None:
            raise UniLoomError(
                ErrorCode.SNAPSHOT_NOT_FOUND,
                f"Workspace '{workspace_id}' has no active snapshot yet",
                details={"workspace_id": workspace_id},
            )
        return active.id

    async def activate_snapshot(self, snapshot_id: str) -> SnapshotRecord:
        """Marks the specified snapshot as active."""
        async with self._lock, self._transaction() as conn:
            async with conn.execute("SELECT 1 FROM snapshots WHERE id = ?", (snapshot_id,)) as cur:
                if await cur.fetchone() is None:
                    raise UniLoomError(
                        ErrorCode.SNAPSHOT_NOT_FOUND,
                        f"Snapshot not found: {snapshot_id}",
                        details={"snapshot_id": snapshot_id},
                    )
            await conn.execute("UPDATE snapshots SET is_active = 0 WHERE is_active = 1 AND id != ?", (snapshot_id,))
            async with conn.execute(
                f"UPDATE snapshots SET is_active = 1 WHERE id = ? RETURNING {_SNAPSHOT_COLUMNS}",
                (snapshot_id,),
            ) as cur:
                row = await cur.fetchone()
            assert row is not None
            return self._row_to_snapshot(row)

    async def write_local_snapshot(
        self,
        *,
        snapshot_id: str,
        label: str,
        version_tag: str | None,
        metadata: dict[str, Any],
        blobs: list[LocalBlobInput],
        entries: list[VirtualFileInput],
        activate: bool = True,
    ) -> SnapshotRecord:
        """Atomically upserts local blobs and inserts a new snapshot with its VFS entries."""
        now = datetime.now(UTC)
        now_iso = now.isoformat()

        async with self._lock, self._transaction() as conn:
            if blobs:
                await conn.executemany(
                    """
                    INSERT INTO blobs (status, size, mount_id, local_path, mtime_ns, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (mount_id, local_path)
                    WHERE mount_id IS NOT NULL AND local_path IS NOT NULL
                    DO UPDATE SET
                        sha256 = CASE
                            WHEN blobs.size = excluded.size AND blobs.mtime_ns IS excluded.mtime_ns THEN blobs.sha256
                            ELSE NULL
                        END,
                        size = excluded.size,
                        mtime_ns = excluded.mtime_ns,
                        updated_at = excluded.updated_at
                    """,
                    [
                        (
                            BlobStatus.LOCAL_MOUNTED.value,
                            blob.size,
                            blob.mount_id,
                            blob.local_path,
                            blob.mtime_ns,
                            now_iso,
                            now_iso,
                        )
                        for blob in blobs
                    ],
                )

            blob_id_map: dict[tuple[str, str], int] = {}
            mount_ids = sorted({blob.mount_id for blob in blobs})
            if mount_ids:
                placeholders = ",".join("?" for _ in mount_ids)
                async with conn.execute(
                    f"SELECT id, mount_id, local_path FROM blobs WHERE mount_id IN ({placeholders})",
                    mount_ids,
                ) as cur:
                    for row in await cur.fetchall():
                        blob_id_map[(str(row["mount_id"]), str(row["local_path"]))] = int(row["id"])

            if activate:
                await conn.execute("UPDATE snapshots SET is_active = 0 WHERE is_active = 1")

            await conn.execute(
                """
                INSERT INTO snapshots (id, label, source_type, version_tag, is_active, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    label,
                    SnapshotSourceType.LOCAL.value,
                    version_tag,
                    1 if activate else 0,
                    json.dumps(metadata, ensure_ascii=False),
                    now_iso,
                ),
            )

            if entries:
                await conn.executemany(
                    """
                    INSERT INTO virtual_files (
                        snapshot_id, path, name, parent_path, entry_type,
                        blob_id, size, layer_priority, metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            snapshot_id,
                            entry.path,
                            entry.name,
                            entry.parent_path,
                            entry.entry_type.value,
                            blob_id_map.get(entry.blob_key) if entry.blob_key is not None else None,
                            entry.size,
                            entry.layer_priority,
                            entry.metadata_json,
                        )
                        for entry in entries
                    ],
                )

        return SnapshotRecord(
            id=snapshot_id,
            label=label,
            source_type=SnapshotSourceType.LOCAL,
            version_tag=version_tag,
            is_active=activate,
            metadata=dict(metadata),
            created_at=now,
        )

    async def list_vfs_entries(
        self,
        *,
        snapshot_id: str,
        parent_path: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[VfsNodeItem], int]:
        """Lists direct children under a VFS directory with offset/limit pagination."""
        if parent_path is None:
            where_sql = "snapshot_id = ? AND parent_path IS NULL"
            params: tuple[Any, ...] = (snapshot_id,)
        else:
            where_sql = "snapshot_id = ? AND parent_path = ?"
            params = (snapshot_id, parent_path)

        async with self._lock:
            return await self._query_vfs_page(
                snapshot_id=snapshot_id,
                from_sql="virtual_files",
                where_sql=where_sql,
                order_by="entry_type DESC, name ASC",
                params=params,
                offset=offset,
                limit=limit,
            )

    async def get_vfs_tree(self, *, snapshot_id: str, parent_path: str | None) -> list[VfsTreeNode]:
        """Returns direct subdirectory nodes for lazy tree expansion."""
        if parent_path is None:
            where_sql = "snapshot_id = ? AND parent_path IS NULL AND entry_type = 'folder'"
            params: tuple[Any, ...] = (snapshot_id,)
        else:
            where_sql = "snapshot_id = ? AND parent_path = ? AND entry_type = 'folder'"
            params = (snapshot_id, parent_path)

        async with self._lock:
            conn = self._require_conn()
            async with conn.execute(
                f"SELECT name, path FROM virtual_files WHERE {where_sql} ORDER BY name ASC",
                params,
            ) as cur:
                rows = list(await cur.fetchall())

            if not rows:
                return []

            stats = await self._get_folder_stats_batch(snapshot_id, [str(row["path"]) for row in rows])
            return [
                VfsTreeNode(
                    name=str(row["name"]),
                    path=str(row["path"]),
                    children_count=stats.get(str(row["path"]), (0, False))[0],
                    has_subdirectories=stats.get(str(row["path"]), (0, False))[1],
                )
                for row in rows
            ]

    async def search_vfs_entries(
        self,
        *,
        snapshot_id: str,
        query: str,
        field: VfsSearchField,
        offset: int,
        limit: int,
    ) -> tuple[list[VfsNodeItem], int]:
        """Searches VFS entries by name or path using FTS5 trigram with LIKE fallback for short queries."""
        column = _VFS_SEARCH_COLUMNS[field]

        async with self._lock:
            if not query:
                return await self._query_vfs_page(
                    snapshot_id=snapshot_id,
                    from_sql="virtual_files",
                    where_sql="snapshot_id = ?",
                    order_by="entry_type DESC, path ASC",
                    params=(snapshot_id,),
                    offset=offset,
                    limit=limit,
                )

            if len(query) >= 3:
                fts_expr = format_fts_phrase(query, column=column)
                if fts_expr is None:
                    return [], 0
                return await self._query_vfs_page(
                    snapshot_id=snapshot_id,
                    from_sql="virtual_files_fts JOIN virtual_files vf ON vf.id = virtual_files_fts.rowid",
                    where_sql="virtual_files_fts MATCH ? AND vf.snapshot_id = ?",
                    order_by="vf.entry_type DESC, vf.path ASC",
                    params=(fts_expr, snapshot_id),
                    offset=offset,
                    limit=limit,
                    alias="vf.",
                )

            return await self._query_vfs_page(
                snapshot_id=snapshot_id,
                from_sql="virtual_files",
                where_sql=f"snapshot_id = ? AND {column} LIKE ? ESCAPE '\\'",
                order_by="entry_type DESC, path ASC",
                params=(snapshot_id, f"%{escape_like(query)}%"),
                offset=offset,
                limit=limit,
            )

    async def _query_vfs_page(
        self,
        *,
        snapshot_id: str,
        from_sql: str,
        where_sql: str,
        order_by: str,
        params: tuple[Any, ...],
        offset: int,
        limit: int,
        alias: str = "",
    ) -> tuple[list[VfsNodeItem], int]:
        conn = self._require_conn()
        total = await count_rows(conn, from_sql, where_sql, params)
        if total == 0:
            return [], 0

        cols = prefixed_columns(_VFS_NODE_COLUMNS, alias)
        async with conn.execute(
            f"SELECT {cols} FROM {from_sql} WHERE {where_sql} ORDER BY {order_by} LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ) as cur:
            rows = await cur.fetchall()

        return await self._hydrate_vfs_nodes(snapshot_id, rows), total

    async def _hydrate_vfs_nodes(
        self,
        snapshot_id: str,
        rows: Iterable[aiosqlite.Row],
    ) -> list[VfsNodeItem]:
        row_list = list(rows)
        folder_paths = [str(row["path"]) for row in row_list if row["entry_type"] == VfsEntryType.FOLDER.value]
        stats = await self._get_folder_stats_batch(snapshot_id, folder_paths)
        return [
            VfsNodeItem(
                id=int(row["id"]),
                snapshot_id=str(row["snapshot_id"]),
                name=str(row["name"]),
                path=str(row["path"]),
                parent_path=row["parent_path"],
                entry_type=VfsEntryType(row["entry_type"]),
                size=int(row["size"]),
                blob_id=int(row["blob_id"]) if row["blob_id"] is not None else None,
                layer_priority=int(row["layer_priority"]),
                children_count=stats.get(str(row["path"]), (0, False))[0],
            )
            for row in row_list
        ]

    async def _get_folder_stats_batch(
        self,
        snapshot_id: str,
        folder_paths: list[str],
    ) -> dict[str, tuple[int, bool]]:
        if not folder_paths:
            return {}
        conn = self._require_conn()
        placeholders = ",".join("?" for _ in folder_paths)
        async with conn.execute(
            f"""
            SELECT
                parent_path,
                COUNT(*) AS cnt,
                MAX(CASE WHEN entry_type = 'folder' THEN 1 ELSE 0 END) AS has_subdir
            FROM virtual_files
            WHERE snapshot_id = ? AND parent_path IN ({placeholders})
            GROUP BY parent_path
            """,
            (snapshot_id, *folder_paths),
        ) as cur:
            return {str(row["parent_path"]): (int(row["cnt"]), bool(row["has_subdir"])) for row in await cur.fetchall()}

    @staticmethod
    def _row_to_snapshot(row: aiosqlite.Row) -> SnapshotRecord:
        indexed_at_raw = row["indexed_at"]
        return SnapshotRecord(
            id=str(row["id"]),
            label=str(row["label"]),
            source_type=SnapshotSourceType(row["source_type"]),
            version_tag=row["version_tag"],
            is_active=bool(row["is_active"]),
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            created_at=datetime.fromisoformat(row["created_at"]),
            indexed_plugin_id=str(row["indexed_plugin_id"]) if row["indexed_plugin_id"] else None,
            indexed_at=datetime.fromisoformat(indexed_at_raw) if indexed_at_raw else None,
        )


__all__ = ["LocalBlobInput", "SnapshotFileForIndex", "VirtualFileInput", "WorkspaceDatabase"]
