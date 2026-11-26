"""Tests for HTTP Range media streaming."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

from openvideo_server.api.routes_media import (
    ByteRange,
    RangeNotSatisfiable,
    parse_range_header,
)
from openvideo_server.config import AppConfig, NetworkConfig, SourceConfig
from openvideo_server.main import create_app


@pytest.mark.parametrize(
    ("range_header", "expected"),
    [
        ("bytes=2-5", ByteRange(start=2, end=5)),
        ("bytes=6-", ByteRange(start=6, end=9)),
        ("bytes=-3", ByteRange(start=7, end=9)),
        ("bytes=8-99", ByteRange(start=8, end=9)),
    ],
)
def test_parse_range_header(range_header: str, expected: ByteRange) -> None:
    assert parse_range_header(range_header, 10) == expected


@pytest.mark.parametrize(
    "range_header",
    ["items=0-1", "bytes=-0", "bytes=10-", "bytes=5-3", "bytes=0-1,4-5"],
)
def test_parse_range_header_rejects_unsatisfiable_ranges(
    range_header: str,
) -> None:
    with pytest.raises(RangeNotSatisfiable):
        parse_range_header(range_header, 10)


@pytest.mark.asyncio
async def test_range_request_streams_requested_bytes(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    media_path = source_path / "clip.mp4"
    media_path.write_bytes(b"0123456789")
    app = create_app(
        _config(source_path),
        database_path=tmp_path / "database.db",
    )
    entry_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        response = await client.get(
            f"/api/v1/media/{entry_id}/stream",
            headers={"Range": "bytes=2-5"},
        )

    assert response.status_code == 206
    assert response.content == b"2345"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["content-length"] == "4"


@pytest.mark.asyncio
async def test_stream_returns_full_file_without_range_header(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        _config(source_path),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        response = await client.get(f"/api/v1/media/{media_id}/stream")

    assert response.status_code == 200
    assert response.content == b"video"
    assert response.headers["content-length"] == "5"
    assert response.headers["accept-ranges"] == "bytes"


@pytest.mark.asyncio
async def test_m4a_stream_uses_audio_mp4_content_type(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "track.m4a").write_bytes(b"audio")
    app = create_app(
        _config(source_path),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        response = await client.get(
            f"/api/v1/media/{media_id}/stream",
            headers={"Range": "bytes=0-1"},
        )

    assert response.status_code == 206
    assert response.headers["content-type"] == "audio/mp4"


@pytest.mark.asyncio
async def test_stream_rejects_unsatisfiable_range_and_requires_pairing(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    public_app = create_app(
        _config(source_path),
        database_path=tmp_path / "public.db",
    )
    media_id = public_app.state.browser.browse_source("films").entries[0].id

    async with _client_for(public_app) as client:
        invalid_range = await client.get(
            f"/api/v1/media/{media_id}/stream",
            headers={"Range": "bytes=8-10"},
        )
    assert invalid_range.status_code == 416
    assert invalid_range.headers["content-range"] == "bytes */5"

    protected_app = create_app(
        _config(source_path, require_pairing=True),
        database_path=tmp_path / "protected.db",
    )
    protected_media_id = (
        protected_app.state.browser.browse_source("films").entries[0].id
    )
    async with _unauth_client_for(protected_app) as client:
        protected = await client.get(f"/api/v1/media/{protected_media_id}/stream")
    assert protected.status_code == 401


@pytest.mark.asyncio
async def test_download_route_serves_original_file(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    app = create_app(
        _config(source_path),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        primary = await client.get(f"/api/v1/media/{media_id}/download")
        legacy = await client.get(f"/api/v1/download/{media_id}")

    for response in (primary, legacy):
        assert response.status_code == 200
        assert response.content == b"video"
        assert response.headers["content-type"] == "video/mp4"
        assert response.headers["content-disposition"] == (
            'attachment; filename="clip.mp4"'
        )


@pytest.mark.asyncio
async def test_m4a_download_uses_audio_mp4_content_type(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "track.m4a").write_bytes(b"audio")
    app = create_app(
        _config(source_path),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        response = await client.get(f"/api/v1/media/{media_id}/download")

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mp4"
    assert response.headers["content-disposition"] == (
        'attachment; filename="track.m4a"'
    )


@pytest.mark.asyncio
async def test_download_route_rejects_unknown_media_and_requires_pairing(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"video")
    public_app = create_app(
        _config(source_path),
        database_path=tmp_path / "public.db",
    )

    async with _client_for(public_app) as client:
        unknown = await client.get("/api/v1/media/unknown/download")
    assert unknown.status_code == 404

    protected_app = create_app(
        _config(source_path, require_pairing=True),
        database_path=tmp_path / "protected.db",
    )
    protected_media_id = (
        protected_app.state.browser.browse_source("films").entries[0].id
    )
    async with _unauth_client_for(protected_app) as client:
        protected = await client.get(f"/api/v1/media/{protected_media_id}/download")
    assert protected.status_code == 401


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


def _config(source_path: Path, *, require_pairing: bool = True) -> AppConfig:
    return AppConfig(
        network=NetworkConfig(require_pairing=require_pairing),
        sources=[SourceConfig(id="films", name="Films", path=source_path)],
    )
