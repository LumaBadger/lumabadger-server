"""Tests for playback progress persistence."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from openvideo_server.config import AppConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app
from openvideo_server.storage.db import connect_database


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
            network=NetworkConfig(require_pairing=False),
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

    async with connect_database(database_path) as database:
        async with database.execute(
            """
            SELECT media_id, device_id, position_seconds, duration_seconds, completed
            FROM playback_history
            """
        ) as cursor:
            row = await cursor.fetchone()
        async with database.execute("SELECT COUNT(*) FROM playback_history") as cursor:
            count_row = await cursor.fetchone()

    assert row is not None
    assert count_row is not None
    assert row == (media_id, None, 95.0, 100.0, 1)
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
            network=NetworkConfig(require_pairing=False),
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
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        response = await client.put(
            f"/api/v1/history/{media_id}",
            json={"position_seconds": 50, "duration_seconds": 100},
        )

    assert response.status_code == 401


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
