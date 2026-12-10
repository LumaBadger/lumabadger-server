"""Tests for the public server information endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from openvideo_server import __version__
from openvideo_server.api.routes_server import (
    CAPABILITY_VERSION,
    NATIVE_AUDIO_CODECS,
    NATIVE_AUDIO_CONTAINERS,
)
from openvideo_server.config import AppConfig, NetworkConfig, ServerConfig
from openvideo_server.discovery.bonjour import server_id_for
from openvideo_server.main import create_app


@pytest.mark.asyncio
async def test_server_info_reports_version_pairing_and_capabilities(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppConfig(
            server=ServerConfig(name="Test Media Server"),
            network=NetworkConfig(require_pairing=True),
        ),
        database_path=tmp_path / "database.db",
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
        "capabilities": [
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
            "download_jobs",
            "download_quality_renditions",
        ],
        "audio_capabilities": {
            "containers": NATIVE_AUDIO_CONTAINERS,
            "codecs": NATIVE_AUDIO_CODECS,
        },
    }


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
