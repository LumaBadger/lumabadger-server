"""Tests for database schema initialization."""

from pathlib import Path

import aiosqlite
import pytest

from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.migrations import INITIAL_SCHEMA


@pytest.mark.asyncio
async def test_initialize_database_creates_schema_and_is_idempotent(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "database" / "lumabadger.db"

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
async def test_initialize_database_renames_legacy_download_bytes_column(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "lumabadger.db"
    legacy_schema = INITIAL_SCHEMA.replace("size_bytes INTEGER", "bytes INTEGER")
    assert "bytes INTEGER" in legacy_schema

    async with aiosqlite.connect(database_path) as database:
        await database.executescript(legacy_schema)
        await database.execute(
            """
            INSERT INTO paired_devices
                (id, device_name, client_token, paired_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("device-1", "Test Device", "token", 1, 1),
        )
        await database.execute(
            """
            INSERT INTO download_jobs (
                id, device_id, dedup_key, media_id, source_path,
                source_fingerprint, profile, extension, status, bytes,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "job-1",
                "device-1",
                "dedup-1",
                "media-1",
                "/media/clip.mkv",
                "123:456",
                "{}",
                "mp4",
                "ready",
                42,
                1_000,
                1_000,
            ),
        )
        await database.commit()

    await initialize_database(database_path)

    async with connect_database(database_path) as database:
        async with database.execute("PRAGMA table_info(download_jobs)") as cursor:
            columns = {str(row[1]) for row in await cursor.fetchall()}
        async with database.execute(
            "SELECT size_bytes FROM download_jobs WHERE id = ?",
            ("job-1",),
        ) as cursor:
            row = await cursor.fetchone()

    assert "size_bytes" in columns
    assert "bytes" not in columns
    assert row == (42,)


@pytest.mark.asyncio
async def test_initialize_database_enforces_foreign_key_relationships(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "lumabadger.db"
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
