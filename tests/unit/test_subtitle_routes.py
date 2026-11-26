"""Tests for the WebVTT subtitle route."""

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


class _FakeProcess:
    def __init__(self, stdout: bytes = b"", returncode: int = 0) -> None:
        self._stdout = stdout
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, b""


_PROBE_OUTPUT = b"""
{
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264"},
    {"index": 1, "codec_type": "subtitle", "codec_name": "subrip"}
  ]
}
"""


@pytest.mark.asyncio
async def test_subtitle_route_probes_and_returns_webvtt(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        subtitle_cache_directory=tmp_path / "subtitles",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        commands.append(args)
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        Path(args[-1]).write_bytes(b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.get(
                f"/api/v1/subtitles/{media_id}/1.vtt",
            )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/vtt")
    assert response.content.startswith(b"WEBVTT")
    assert commands[1][commands[1].index("-map") + 1] == "0:1"


@pytest.mark.asyncio
async def test_subtitle_route_rejects_non_subtitle_stream(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        subtitle_cache_directory=tmp_path / "subtitles",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    create_process = AsyncMock(
        return_value=_FakeProcess(
            stdout=b'{"streams":[{"index":0,"codec_type":"video"}]}'
        )
    )

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            response = await client.get(f"/api/v1/subtitles/{media_id}/0.vtt")

    assert response.status_code == 404
    create_process.assert_awaited_once()


@pytest.mark.asyncio
async def test_subtitle_route_respects_pairing_requirement(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        subtitle_cache_directory=tmp_path / "subtitles",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _unauth_client_for(app) as client:
        response = await client.get(f"/api/v1/subtitles/{media_id}/1.vtt")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_sidecar_subtitle_route_converts_external_file(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    (source_path / "clip.en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        subtitle_cache_directory=tmp_path / "subtitles",
    )
    media_id = next(
        entry.id
        for entry in app.state.browser.browse_source("films").entries
        if entry.name == "clip.mp4"
    )
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        commands.append(args)
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        Path(args[-1]).write_bytes(b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.get(
                f"/api/v1/subtitles/{media_id}/sidecar/0.vtt",
            )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/vtt")
    assert response.content.startswith(b"WEBVTT")
    assert any("clip.en.srt" in argument for argument in commands[-1])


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
