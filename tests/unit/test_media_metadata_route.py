"""Tests for the probed media metadata endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

from openvideo_server.config import AppConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app

_PROBE_OUTPUT = b"""
{
  "format": {"format_name": "mov,mp4,m4a", "duration": "14.25"},
  "streams": [{
    "index": 0,
    "codec_type": "video",
    "codec_name": "h264",
    "width": 1080,
    "height": 1920,
    "display_aspect_ratio": "9:16",
    "side_data_list": [{"rotation": 90}]
  }]
}
"""


class _FakeProcess:
    def __init__(
        self,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int = 0,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr


@pytest.mark.asyncio
async def test_media_metadata_route_returns_probe_result_without_path(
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
    process = _FakeProcess(stdout=_PROBE_OUTPUT)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        async with _client_for(app) as client:
            response = await client.get(f"/api/v1/media/{media_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["format_name"] == "mov,mp4,m4a"
    assert body["duration_seconds"] == 14.25
    assert body["streams"][0]["codec_name"] == "h264"
    assert body["streams"][0]["aspect_ratio"] == pytest.approx(16 / 9)
    assert body["streams"][0]["rotation_degrees"] == 90
    assert str(source_path) not in response.text


@pytest.mark.asyncio
async def test_media_metadata_route_obeys_pairing_gate(tmp_path: Path) -> None:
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
    create_process = AsyncMock()

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _unauth_client_for(app) as client:
            response = await client.get(f"/api/v1/media/{media_id}")

    assert response.status_code == 401
    create_process.assert_not_awaited()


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
