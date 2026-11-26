"""Tests for the cached thumbnail endpoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

from openvideo_server.config import AppConfig, CacheConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app
from openvideo_server.media.probe import MediaProbeResult, ProbeError


class _FakeProcess:
    returncode = 0

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"", b""


@pytest.mark.asyncio
async def test_thumbnail_route_returns_cached_jpeg_and_uses_configured_dimension(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    cache_path = tmp_path / "thumbnails"
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            cache=CacheConfig(thumbnail_max_dimension=320),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=cache_path,
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"\xff\xd8jpeg")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    probe = AsyncMock(return_value=MediaProbeResult(duration_seconds=12.0, streams=[]))
    with (
        patch("asyncio.create_subprocess_exec", create_process),
        patch("openvideo_server.api.routes_media.probe_media", probe),
    ):
        async with _client_for(app) as client:
            first = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")
            second = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")

    assert first.status_code == 200
    assert first.headers["content-type"] == "image/jpeg"
    assert first.content == b"\xff\xd8jpeg"
    assert second.content == first.content
    assert create_process.await_count == 1
    probe.assert_awaited_once()
    call = create_process.await_args
    assert call is not None
    assert call.args[call.args.index("-ss") + 1] == "1.200"
    assert "min(320,iw)" in call.args[call.args.index("-vf") + 1]


@pytest.mark.asyncio
async def test_thumbnail_route_accepts_size_query_without_extension(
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
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"\xff\xd8jpeg")
        return _FakeProcess()

    probe = AsyncMock(return_value=MediaProbeResult(duration_seconds=30.0, streams=[]))
    with (
        patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(side_effect=fake_create_process),
        ),
        patch("openvideo_server.api.routes_media.probe_media", probe),
    ):
        async with _client_for(app) as client:
            response = await client.get(
                f"/api/v1/thumbnails/{media_id}",
                params={"size": 480},
            )

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == b"\xff\xd8jpeg"


@pytest.mark.asyncio
async def test_thumbnail_route_serves_audio_artwork_without_seeking(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "track.m4a").write_bytes(b"audio")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="music", name="Music", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    media_id = app.state.browser.browse_source("music").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"\xff\xd8artwork")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    probe = AsyncMock()
    with (
        patch("asyncio.create_subprocess_exec", create_process),
        patch("openvideo_server.api.routes_media.probe_media", probe),
    ):
        async with _client_for(app) as client:
            response = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == b"\xff\xd8artwork"
    probe.assert_not_awaited()
    call = create_process.await_args
    assert call is not None
    assert "-ss" not in call.args
    assert call.args[call.args.index("-map") + 1] == "0:v:0"


@pytest.mark.asyncio
async def test_thumbnail_route_without_extension_rejects_unknown_media(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    create_process = AsyncMock()

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            response = await client.get(
                "/api/v1/thumbnails/unknown",
                params={"size": 480},
            )

    assert response.status_code == 404
    create_process.assert_not_awaited()


@pytest.mark.asyncio
async def test_thumbnail_route_requires_pairing(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(require_pairing=True),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    create_process = AsyncMock()

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _unauth_client_for(app) as client:
            response = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")

    assert response.status_code == 401
    create_process.assert_not_awaited()


@pytest.mark.asyncio
async def test_thumbnail_route_generates_wmv_thumbnail(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.wmv").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"\xff\xd8jpeg")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    probe = AsyncMock(return_value=MediaProbeResult(duration_seconds=60.0, streams=[]))
    with (
        patch("asyncio.create_subprocess_exec", create_process),
        patch("openvideo_server.api.routes_media.probe_media", probe),
    ):
        async with _client_for(app) as client:
            response = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == b"\xff\xd8jpeg"
    create_process.assert_awaited_once()
    call = create_process.await_args
    assert call is not None
    assert call.args[call.args.index("-ss") + 1] == "6.000"


@pytest.mark.asyncio
async def test_thumbnail_route_still_renders_when_probe_fails(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.avi").write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        thumbnail_cache_directory=tmp_path / "thumbnails",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"\xff\xd8jpeg")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    probe = AsyncMock(side_effect=ProbeError("unreadable"))
    with (
        patch("asyncio.create_subprocess_exec", create_process),
        patch("openvideo_server.api.routes_media.probe_media", probe),
    ):
        async with _client_for(app) as client:
            response = await client.get(f"/api/v1/thumbnails/{media_id}.jpg")

    assert response.status_code == 200
    assert response.content == b"\xff\xd8jpeg"
    probe.assert_awaited_once()
    call = create_process.await_args
    assert call is not None
    assert call.args[call.args.index("-ss") + 1] == "0.000"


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
