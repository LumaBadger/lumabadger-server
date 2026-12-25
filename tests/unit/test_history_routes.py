"""Tests for playback progress persistence."""

import threading
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from support import TEST_DEVICE_ID, authed_client_for, ensure_test_device

from lumabadger_server.config import AppConfig, NetworkConfig, SourceConfig
from lumabadger_server.core.browser import EntryKind
from lumabadger_server.main import create_app
from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import upsert_playback_progress


@pytest.mark.asyncio
async def test_progress_update_is_idempotent_and_derives_completed(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    database_path = tmp_path / "database.db"
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=database_path,
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        first = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 20, "duration_seconds": 100},
        )
        resumed = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 95, "duration_seconds": 100},
        )

    assert first.status_code == 200
    assert first.json()["completed"] is False
    assert resumed.status_code == 200
    assert resumed.json()["completed"] is True
    assert resumed.json()["position_seconds"] == 95
    updated_at = datetime.fromisoformat(resumed.json()["updated_at"])
    assert updated_at.tzinfo == UTC

    async with connect_database(database_path) as database:
        async with database.execute(
            """
            SELECT media_id, device_id, position_seconds, duration_seconds, completed,
                updated_at
            FROM playback_history
            """
        ) as cursor:
            row = await cursor.fetchone()
        async with database.execute("SELECT COUNT(*) FROM playback_history") as cursor:
            count_row = await cursor.fetchone()

    assert row is not None
    assert count_row is not None
    assert row == (
        media_id,
        TEST_DEVICE_ID,
        95.0,
        100.0,
        1,
        int(updated_at.timestamp()),
    )
    assert count_row[0] == 1


@pytest.mark.asyncio
async def test_progress_update_rejects_invalid_values_and_unknown_media(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        invalid_position = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 101, "duration_seconds": 100},
        )
        invalid_duration = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 0, "duration_seconds": 0},
        )
        unknown_media = await client.put(
            "/api/v1/history/unknown",
            json={"position_seconds": 0, "duration_seconds": 100},
        )

    assert invalid_position.status_code == 422
    assert invalid_duration.status_code == 422
    assert unknown_media.status_code == 404


@pytest.mark.asyncio
async def test_progress_update_obeys_pairing_gate(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _unauth_client_for(app) as client:
        response = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 50, "duration_seconds": 100},
        )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_history_listing_includes_unavailable_media_newest_first(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    (source_path / "song.mp3").write_bytes(b"audio")
    database_path = tmp_path / "database.db"
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=database_path,
    )
    entries = {
        entry.name: entry.id
        for entry in app.state.browser.browse_source("films").entries
    }
    clip_id = entries["clip.mp4"]
    song_id = entries["song.mp3"]
    lookup_threads: list[int] = []
    original_lookup = app.state.browser.get_media_name_and_kind

    def record_lookup(media_id: str) -> tuple[str, EntryKind]:
        lookup_threads.append(threading.get_ident())
        return original_lookup(media_id)

    monkeypatch.setattr(
        app.state.browser,
        "get_media_name_and_kind",
        record_lookup,
    )

    await initialize_database(database_path)
    await ensure_test_device(database_path)
    async with connect_database(database_path) as database:
        await upsert_playback_progress(
            database,
            clip_id,
            15.0,
            120.0,
            False,
            1_700_000_000,
            device_id=TEST_DEVICE_ID,
        )
        await upsert_playback_progress(
            database,
            song_id,
            30.0,
            240.0,
            False,
            1_700_000_100,
            device_id=TEST_DEVICE_ID,
        )
        await upsert_playback_progress(
            database,
            "unknown-media",
            1.0,
            10.0,
            False,
            1_700_000_200,
            device_id=TEST_DEVICE_ID,
        )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/history")

    assert response.status_code == 200
    body = response.json()
    items = body["items"]
    assert body["total"] == 3
    assert [item["media_id"] for item in items] == ["unknown-media", song_id, clip_id]
    assert items[0]["available"] is False
    assert items[0]["name"] is None
    assert items[0]["kind"] == "other"
    assert items[0]["position_seconds"] == 1.0
    assert items[0]["duration_seconds"] == 10.0
    assert datetime.fromisoformat(items[0]["updated_at"]) == datetime.fromtimestamp(
        1_700_000_200,
        tz=UTC,
    )
    assert items[1]["name"] == "song.mp3"
    assert items[1]["kind"] == "audio"
    assert items[1]["available"] is True
    assert items[1]["position_seconds"] == 30.0
    assert items[1]["duration_seconds"] == 240.0
    assert datetime.fromisoformat(items[1]["updated_at"]) == datetime.fromtimestamp(
        1_700_000_100,
        tz=UTC,
    )
    assert items[2]["name"] == "clip.mp4"
    assert items[2]["kind"] == "video"
    assert items[2]["available"] is True
    assert lookup_threads
    assert threading.get_ident() not in lookup_threads


@pytest.mark.asyncio
async def test_history_listing_returns_empty_items(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/history")

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "offset": 0,
        "limit": 200,
        "has_more": False,
    }


@pytest.mark.asyncio
async def test_history_listing_paginates_history_including_unavailable(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    (source_path / "song.mp3").write_bytes(b"audio")
    database_path = tmp_path / "database.db"
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=database_path,
    )
    entries = {
        entry.name: entry.id
        for entry in app.state.browser.browse_source("films").entries
    }

    await initialize_database(database_path)
    await ensure_test_device(database_path)
    async with connect_database(database_path) as database:
        await upsert_playback_progress(
            database,
            entries["clip.mp4"],
            15.0,
            120.0,
            False,
            1_700_000_000,
            device_id=TEST_DEVICE_ID,
        )
        await upsert_playback_progress(
            database,
            entries["song.mp3"],
            30.0,
            240.0,
            False,
            1_700_000_100,
            device_id=TEST_DEVICE_ID,
        )
        await upsert_playback_progress(
            database,
            "unknown-media",
            1.0,
            10.0,
            False,
            1_700_000_200,
            device_id=TEST_DEVICE_ID,
        )

    async with _client_for(app) as client:
        response = await client.get(
            "/api/v1/history",
            params={"limit": 1, "offset": 1},
        )
        invalid = await client.get("/api/v1/history", params={"limit": 0})

    assert response.status_code == 200
    body = response.json()
    assert [item["media_id"] for item in body["items"]] == [entries["song.mp3"]]
    assert body["items"][0]["available"] is True
    assert body["total"] == 3
    assert body["offset"] == 1
    assert body["limit"] == 1
    assert body["has_more"] is True
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_history_resolves_only_requested_page(tmp_path: Path) -> None:
    database_path = tmp_path / "large.db"
    app = create_app(AppConfig(), database_path=database_path)
    await initialize_database(database_path)
    await ensure_test_device(database_path)
    async with connect_database(database_path) as database:
        for index in range(201):
            await upsert_playback_progress(
                database,
                f"clip-{index:03d}",
                1,
                10,
                False,
                100,
                device_id=TEST_DEVICE_ID,
            )

    async with _client_for(app) as client:
        with patch.object(
            app.state.browser,
            "get_media_name_and_kind",
            wraps=app.state.browser.get_media_name_and_kind,
        ) as resolve:
            last = (await client.get("/api/v1/history?offset=200")).json()
            empty = (await client.get("/api/v1/history?offset=201")).json()
            resolve.assert_called_once_with("clip-200")
    assert last["total"] == empty["total"] == 201
    assert not last["has_more"] and not empty["has_more"]
    assert last["items"][0]["available"] is False
    assert empty["items"] == []


@pytest.mark.asyncio
async def test_history_listing_obeys_pairing_gate(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )

    async with _unauth_client_for(app) as client:
        response = await client.get("/api/v1/history")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_delete_history_item_removes_only_that_media(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    (source_path / "song.mp3").write_bytes(b"audio")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    entries = {
        entry.name: entry.id
        for entry in app.state.browser.browse_source("films").entries
    }
    clip_id = entries["clip.mp4"]
    song_id = entries["song.mp3"]

    async with _client_for(app) as client:
        await client.put(
            f"/api/v1/history/{clip_id}",
            json={"position_seconds": 10, "duration_seconds": 100},
        )
        await client.put(
            f"/api/v1/history/{song_id}",
            json={"position_seconds": 20, "duration_seconds": 100},
        )

        deleted = await client.delete(f"/api/v1/history/{clip_id}")
        listing = await client.get("/api/v1/history")
        missing = await client.delete(f"/api/v1/history/{clip_id}")

    assert deleted.status_code == 204
    assert deleted.content == b""
    assert [item["media_id"] for item in listing.json()["items"]] == [song_id]
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_clear_history_removes_all_items(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    (source_path / "song.mp3").write_bytes(b"audio")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    entries = [entry.id for entry in app.state.browser.browse_source("films").entries]

    async with _client_for(app) as client:
        for media_id in entries:
            await client.put(
                f"/api/v1/history/{media_id}",
                json={"position_seconds": 10, "duration_seconds": 100},
            )

        cleared = await client.delete("/api/v1/history")
        listing = await client.get("/api/v1/history")

    assert cleared.status_code == 204
    assert cleared.content == b""
    assert listing.json() == {
        "items": [],
        "total": 0,
        "offset": 0,
        "limit": 200,
        "has_more": False,
    }


@pytest.mark.asyncio
async def test_history_deletion_obeys_pairing_gate(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _unauth_client_for(app) as client:
        item = await client.delete(f"/api/v1/history/{media_id}")
        everything = await client.delete("/api/v1/history")

    assert item.status_code == 401
    assert everything.status_code == 401


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with authed_client_for(app) as client:
        yield client


@asynccontextmanager
async def _unauth_client_for(
    app: FastAPI,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
