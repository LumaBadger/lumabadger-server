"""Tests for database schema initialization."""

from pathlib import Path

import aiosqlite
import pytest

from openvideo_server.storage.db import connect_database, initialize_database


@pytest.mark.asyncio
async def test_initialize_database_creates_schema_and_is_idempotent(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "database" / "openvideo.db"

    await initialize_database(database_path)
    await initialize_database(database_path)

    async with connect_database(database_path) as database:
        async with database.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ) as cursor:
            tables = {row[0] for row in await cursor.fetchall()}
        async with database.execute("PRAGMA journal_mode") as cursor:
            row = await cursor.fetchone()
            assert row is not None
            journal_mode = row[0]
        async with database.execute("PRAGMA foreign_keys") as cursor:
            row = await cursor.fetchone()
            assert row is not None
            foreign_keys_enabled = row[0]

    assert tables == {"paired_devices", "playback_history", "download_jobs"}
    assert journal_mode.lower() == "wal"
    assert foreign_keys_enabled == 1


@pytest.mark.asyncio
async def test_initialize_database_enforces_foreign_key_relationships(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "openvideo.db"
    await initialize_database(database_path)

    async with connect_database(database_path) as database:
        with pytest.raises(aiosqlite.IntegrityError):
            await database.execute(
                """
                INSERT INTO playback_history
                    (id, media_id, device_id, duration_seconds, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("history", "media", "missing-device", 60, 1),
            )
        await database.rollback()
        async with database.execute("PRAGMA foreign_keys") as cursor:
            row = await cursor.fetchone()
            assert row is not None
            foreign_keys_enabled = row[0]

    assert foreign_keys_enabled == 1
