# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Shared SQLite query helpers for column prefixing, FTS5/LIKE escaping, and row counting."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import aiosqlite


def prefixed_columns(columns: str, alias: str) -> str:
    if not alias:
        return columns
    return ", ".join(f"{alias}{col.strip()}" for col in columns.split(","))


def escape_like(query: str) -> str:
    return query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def format_fts_phrase(query: str, *, column: str | None = None) -> str | None:
    if "\x00" in query:
        return None
    escaped = query.replace('"', '""')
    return f'{column}:"{escaped}"' if column else f'"{escaped}"'


async def count_rows(
    conn: aiosqlite.Connection,
    from_sql: str,
    where_sql: str,
    params: Sequence[Any],
) -> int:
    async with conn.execute(f"SELECT COUNT(*) AS cnt FROM {from_sql} WHERE {where_sql}", params) as cur:
        row = await cur.fetchone()
    return int(row["cnt"]) if row is not None else 0
