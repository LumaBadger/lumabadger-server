"""Tests for the converted download HTTP routes."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from support import TEST_DEVICE_ID, authed_client_for, ensure_test_device

from lumabadger_server.config import (
    AppConfig,
    DownloadConfig,
    NetworkConfig,
    SourceConfig,
)
from lumabadger_server.main import create_app
from lumabadger_server.media.probe import MediaProbeResult, MediaStreamInfo
from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import DownloadJob, create_download_job


def _probe_result() -> MediaProbeResult:
    return MediaProbeResult(
        duration_seconds=5,
        streams=[
            MediaStreamInfo(index=0, codec_type="video", codec_name="h264"),
            MediaStreamInfo(index=1, codec_type="audio", codec_name="aac"),
        ],
    )


async def _fake_probe(media_path: Path, ffprobe_executable: str = "ffprobe"):
    del media_path, ffprobe_executable
    return _probe_result()


async def _fake_runner(
    ffmpeg_executable: str,
    job_id: str,
    profile,
    source_path: Path,
    output_path: Path,
    manager,
    video_encoder: str,
) -> tuple[int, str]:
    del ffmpeg_executable, job_id, profile, source_path, manager, video_encoder
    output_path.write_bytes(b"converted-bytes")
    return 0, ""


@pytest.mark.asyncio
async def test_download_route_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mkv").write_bytes(b"source-bytes")
    app = _app(tmp_path, source_path)
    monkeypatch.setattr(
        "lumabadger_server.api.routes_downloads.probe_media", _fake_probe
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager._executable_available",
        lambda _: True,
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager.disk_space_available",
        lambda *_: True,
    )
    app.state.download_manager._runner = _fake_runner
    media_id = app.state.browser.browse_source("films").entries[0].id
    payload = {
        "media_id": media_id,
        "quality": "1080p",
        "client_capabilities": {
            "video_codecs": ["h264"],
            "audio_codecs": ["aac"],
            "containers": ["mp4"],
        },
    }

    async with _client_for(app) as client:
        created = await client.post("/api/v1/downloads", json=payload)
        assert created.status_code == 202
        job_id = created.json()["id"]
        assert created.headers["location"] == f"/api/v1/downloads/{job_id}"

        duplicate = await client.post("/api/v1/downloads", json=payload)
        assert duplicate.status_code == 200
        assert duplicate.json()["id"] == job_id

        job = created.json()
        for _ in range(100):
            polled = await client.get(f"/api/v1/downloads/{job_id}")
            assert polled.status_code == 200
            job = polled.json()
            if job["status"] == "ready":
                break
            await asyncio.sleep(0.01)
        assert job["status"] == "ready"
        assert job["file_url"] == f"/api/v1/downloads/{job_id}/file"
        assert job["size_bytes"] == len(b"converted-bytes")

        listing = await client.get("/api/v1/downloads")
        assert listing.status_code == 200
        listing_body = listing.json()
        assert [entry["id"] for entry in listing_body["items"]] == [job_id]
        assert listing_body["total"] == 1
        assert listing_body["offset"] == 0
        assert listing_body["limit"] == 200
        assert listing_body["has_more"] is False

        full = await client.get(f"/api/v1/downloads/{job_id}/file")
        assert full.status_code == 200
        assert full.content == b"converted-bytes"
        assert full.headers["accept-ranges"] == "bytes"
        assert "attachment" in full.headers["content-disposition"]

        partial = await client.get(
            f"/api/v1/downloads/{job_id}/file",
            headers={"Range": "bytes=0-3"},
        )
        assert partial.status_code == 206
        assert partial.content == b"conv"
        assert partial.headers["content-range"] == "bytes 0-3/15"

        ack = await client.post(f"/api/v1/downloads/{job_id}/acknowledge")
        assert ack.status_code == 204

        deleted = await client.delete(f"/api/v1/downloads/{job_id}")
        assert deleted.status_code == 204

        missing = await client.get(f"/api/v1/downloads/{job_id}")
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_download_route_rejects_unconvertible_and_unknown_media(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "cover.jpg").write_bytes(b"image")
    app = _app(tmp_path, source_path)
    monkeypatch.setattr(
        "lumabadger_server.api.routes_downloads.probe_media", _fake_probe
    )
    image_id = app.state.browser.browse_source("films").entries[0].id

    async with _client_for(app) as client:
        unsupported = await client.post(
            "/api/v1/downloads", json={"media_id": image_id}
        )
        assert unsupported.status_code == 415
        assert unsupported.json()["error"] == {
            "code": "unsupported_media_type",
            "message": "Media cannot be converted",
            "details": None,
        }

        unknown = await client.post("/api/v1/downloads", json={"media_id": "missing"})
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_download_route_preserves_domain_error_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "one.mkv").write_bytes(b"one")
    (source_path / "two.mkv").write_bytes(b"two")
    app = _app(
        tmp_path,
        source_path,
        download=DownloadConfig(max_active_jobs_per_device=1),
    )
    monkeypatch.setattr(
        "lumabadger_server.api.routes_downloads.probe_media", _fake_probe
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager._executable_available",
        lambda _: True,
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager.disk_space_available",
        lambda *_: True,
    )
    gate = asyncio.Event()

    async def slow_runner(
        ffmpeg_executable: str,
        job_id: str,
        profile,
        source_path: Path,
        output_path: Path,
        manager,
        video_encoder: str,
    ) -> tuple[int, str]:
        del ffmpeg_executable, job_id, profile, source_path, manager, video_encoder
        await gate.wait()
        output_path.write_bytes(b"converted-bytes")
        return 0, ""

    app.state.download_manager._runner = slow_runner
    media_ids = [entry.id for entry in app.state.browser.browse_source("films").entries]

    try:
        async with _client_for(app) as client:
            first = await client.post(
                "/api/v1/downloads", json={"media_id": media_ids[0]}
            )
            assert first.status_code == 202

            second = await client.post(
                "/api/v1/downloads", json={"media_id": media_ids[1]}
            )
            assert second.status_code == 429
            assert second.headers["retry-after"] == "10"
            assert second.json()["error"] == {
                "code": "DEVICE_LIMIT",
                "message": "Too many active conversions for this device",
                "details": None,
            }
    finally:
        gate.set()


@pytest.mark.asyncio
async def test_download_listing_paginates_jobs(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = _app(tmp_path, source_path)
    database_path = tmp_path / "database.db"

    await initialize_database(database_path)
    await ensure_test_device(database_path)
    async with connect_database(database_path) as database:
        for index, job_id in enumerate(["job-a", "job-b", "job-c"]):
            await create_download_job(
                database,
                DownloadJob(
                    id=job_id,
                    device_id=TEST_DEVICE_ID,
                    dedup_key=f"key-{job_id}",
                    media_id="media-1",
                    source_path=str(source_path / "clip.mkv"),
                    source_fingerprint=f"fingerprint-{job_id}",
                    profile="mp4:h264:aac:copy:copy:original:none",
                    extension="mp4",
                    status="ready",
                    progress=1.0,
                    error_code=None,
                    error_message=None,
                    output_path=str(tmp_path / f"{job_id}.mp4"),
                    size_bytes=1,
                    created_at=1_000 + index,
                    updated_at=1_000 + index,
                    ready_at=1_000 + index,
                    acked_at=None,
                    expires_at=None,
                ),
            )

    async with _client_for(app) as client:
        response = await client.get(
            "/api/v1/downloads",
            params={"limit": 1, "offset": 1},
        )
        invalid = await client.get("/api/v1/downloads", params={"limit": 0})

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == ["job-b"]
    assert body["total"] == 3
    assert body["offset"] == 1
    assert body["limit"] == 1
    assert body["has_more"] is True
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_download_listing_serializes_closed_status_enum(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = _app(tmp_path, source_path)
    database_path = tmp_path / "database.db"
    statuses = ["queued", "converting", "ready", "failed", "canceled", "expired"]

    await initialize_database(database_path)
    await ensure_test_device(database_path)

    async with _client_for(app) as client:
        async with connect_database(database_path) as database:
            for index, status in enumerate(statuses):
                await create_download_job(
                    database,
                    DownloadJob(
                        id=f"job-{status}",
                        device_id=TEST_DEVICE_ID,
                        dedup_key=f"key-{status}",
                        media_id="media-1",
                        source_path=str(source_path / "clip.mkv"),
                        source_fingerprint=f"fingerprint-{status}",
                        profile="mp4:h264:aac:copy:copy:original:none",
                        extension="mp4",
                        status=status,
                        progress=None,
                        error_code=None,
                        error_message=None,
                        output_path=None,
                        size_bytes=None,
                        created_at=1_000 + index,
                        updated_at=1_000 + index,
                        ready_at=None,
                        acked_at=None,
                        expires_at=None,
                    ),
                )
        response = await client.get("/api/v1/downloads")

    assert response.status_code == 200
    body = response.json()
    assert [item["status"] for item in body["items"]] == list(reversed(statuses))


@pytest.mark.asyncio
async def test_download_routes_require_pairing(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mkv").write_bytes(b"source")
    app = _app(tmp_path, source_path)
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _unauth_client_for(app) as client:
        response = await client.post("/api/v1/downloads", json={"media_id": media_id})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_download_route_accepts_only_explicit_renditions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mkv").write_bytes(b"source-bytes")
    app = _app(
        tmp_path,
        source_path,
        download=DownloadConfig(max_active_jobs_per_device=10),
    )
    monkeypatch.setattr(
        "lumabadger_server.api.routes_downloads.probe_media", _fake_probe
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager._executable_available",
        lambda _: True,
    )
    monkeypatch.setattr(
        "lumabadger_server.core.download_manager.disk_space_available",
        lambda *_: True,
    )
    app.state.download_manager._runner = _fake_runner
    media_id = app.state.browser.browse_source("films").entries[0].id
    payload = {
        "media_id": media_id,
        "client_capabilities": {
            "video_codecs": ["h264"],
            "audio_codecs": ["aac"],
            "containers": ["mp4"],
        },
    }

    async with _client_for(app) as client:
        for quality in ("480p", "720p", "1080p", None):
            response = await client.post(
                "/api/v1/downloads",
                json={**payload, "quality": quality},
            )
            assert response.status_code == 202, quality
        for quality in ("low", "medium", "high", "auto"):
            response = await client.post(
                "/api/v1/downloads",
                json={**payload, "quality": quality},
            )
            assert response.status_code == 422, quality


def _app(
    tmp_path: Path,
    source_path: Path,
    *,
    download: DownloadConfig | None = None,
) -> FastAPI:
    return create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
            download=download or DownloadConfig(),
        ),
        database_path=tmp_path / "database.db",
        download_cache_directory=tmp_path / "downloads",
    )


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
