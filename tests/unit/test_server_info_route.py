"""Tests for the public server information endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi import FastAPI

from lumabadger_server import __version__
from lumabadger_server.api.routes_server import (
    CAPABILITY_VERSION,
    NATIVE_AUDIO_CODECS,
    NATIVE_AUDIO_CONTAINERS,
)
from lumabadger_server.config import AppConfig, NetworkConfig, ServerConfig
from lumabadger_server.core.conversion_readiness import ConversionReadiness
from lumabadger_server.discovery.bonjour import server_id_for
from lumabadger_server.main import create_app

READY = ConversionReadiness(
    ffmpeg_available=True,
    ffprobe_available=True,
    disk_available=True,
)
NOT_READY = ConversionReadiness(
    ffmpeg_available=False,
    ffprobe_available=False,
    disk_available=True,
)

BASE_CAPABILITIES = [
    "source_browsing",
    "pagination",
    "media_metadata",
    "thumbnails",
    "image_thumbnails",
    "images",
    "audio_artwork",
    "audio_playback",
    "direct_play",
    "audio_direct_play",
    "hls_transcoding",
    "hls_variants",
    "quality_selection",
    "audio_transcoding",
    "remux",
    "webvtt_subtitles",
    "sidecar_subtitles",
    "device_pairing",
    "server_endpoints",
    "history",
    "resume",
    "download",
]
CONVERSION_CAPABILITIES = [
    "download_jobs",
    "download_quality_renditions",
]


@pytest.mark.asyncio
async def test_server_info_reports_version_pairing_and_capabilities(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppConfig(
            server=ServerConfig(name="Test Media Server"),
            network=NetworkConfig(),
        ),
        database_path=tmp_path / "database.db",
        conversion_readiness=lambda: READY,
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/server/info")

    assert response.status_code == 200
    assert response.json() == {
        "name": "Test Media Server",
        "server_id": server_id_for("Test Media Server"),
        "version": __version__,
        "pairing_required": True,
        "pairing_available": False,
        "capability_version": CAPABILITY_VERSION,
        "capabilities": BASE_CAPABILITIES + CONVERSION_CAPABILITIES,
        "audio_capabilities": {
            "containers": NATIVE_AUDIO_CONTAINERS,
            "codecs": NATIVE_AUDIO_CODECS,
        },
    }


@pytest.mark.asyncio
async def test_server_info_omits_conversion_capabilities_when_not_ready(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppConfig(
            server=ServerConfig(name="Test Media Server"),
            network=NetworkConfig(),
        ),
        database_path=tmp_path / "database.db",
        conversion_readiness=lambda: NOT_READY,
    )

    async with _client_for(app) as client:
        response = await client.get("/api/v1/server/info")

    assert response.status_code == 200
    capabilities = response.json()["capabilities"]
    assert capabilities == BASE_CAPABILITIES
    assert "download" in capabilities
    assert "download_jobs" not in capabilities
    assert "download_quality_renditions" not in capabilities


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
