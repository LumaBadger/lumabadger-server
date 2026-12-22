"""Tests for download-job persistence and lifecycle transitions."""

import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
import pytest

from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import (
    DownloadJob,
    acknowledge_download_job,
    count_pending_download_jobs,
    count_queued_download_jobs,
    create_download_job,
    create_paired_device,
    delete_paired_device,
    expire_due_download_jobs,
    find_active_download_job,
    get_download_job,
    list_download_jobs,
    list_download_output_paths,
    mark_download_job_converting,
    mark_download_job_failed,
    mark_download_job_ready,
    recover_interrupted_download_jobs,
)

DEVICE_ID = "device-1"


def _job(
    job_id: str,
    *,
    dedup_key: str = "dedup-1",
    status: str = "queued",
    now: int = 1_000,
) -> DownloadJob:
    return DownloadJob(
        id=job_id,
        device_id=DEVICE_ID,
        dedup_key=dedup_key,
        media_id="media-1",
        source_path="/media/clip.mkv",
        source_fingerprint="123:456",
        profile='{"video":"h264"}',
        extension="mp4",
        status=status,
        progress=None,
        error_code=None,
        error_message=None,
        output_path=None,
        size_bytes=None,
        created_at=now,
        updated_at=now,
        ready_at=None,
        acked_at=None,
        expires_at=None,
    )


@asynccontextmanager
async def _database(tmp_path: Path) -> AsyncGenerator[aiosqlite.Connection, None]:
    database_path = tmp_path / "database.db"
    await initialize_database(database_path)
    async with connect_database(database_path) as database:
        await create_paired_device(
            database,
            device_id=DEVICE_ID,
            device_name="Test Device",
            client_token_hash="token-hash",
            paired_at=1,
        )
        yield database


@pytest.mark.asyncio
async def test_download_jobs_round_trip_and_ordering(tmp_path: Path) -> None:
    async with _database(tmp_path) as database:
        first = await create_download_job(database, _job("job-1", now=100))
        await create_download_job(database, _job("job-2", dedup_key="dedup-2", now=200))

        assert await get_download_job(database, "job-1") == first
        jobs = await list_download_jobs(database, DEVICE_ID)
        assert [job.id for job in jobs] == ["job-2", "job-1"]
        assert await get_download_job(database, "missing") is None


@pytest.mark.asyncio
async def test_active_dedup_key_is_unique_until_expired(tmp_path: Path) -> None:
    async with _database(tmp_path) as database:
        await create_download_job(database, _job("job-1"))

        active = await find_active_download_job(database, "dedup-1")
        assert active is not None
        assert active.id == "job-1"
        with pytest.raises(sqlite3.IntegrityError):
            await create_download_job(database, _job("job-2"))

        await mark_download_job_ready(
            database,
            "job-1",
            output_path="/cache/downloads/job-1.mp4",
            extension="mp4",
            size_bytes=42,
            ready_at=1_100,
            expires_at=2_000,
        )
        with pytest.raises(sqlite3.IntegrityError):
            await create_download_job(database, _job("job-3"))

        await expire_due_download_jobs(database, now=2_000)
        await create_download_job(database, _job("job-4", now=2_100))
        active = await find_active_download_job(database, "dedup-1")
        assert active is not None
        assert active.id == "job-4"


@pytest.mark.asyncio
async def test_pending_counts_track_queued_and_converting(tmp_path: Path) -> None:
    async with _database(tmp_path) as database:
        await create_download_job(database, _job("job-1"))
        await create_download_job(database, _job("job-2", dedup_key="dedup-2"))
        await mark_download_job_converting(database, "job-2", now=1_001)

        assert await count_pending_download_jobs(database, DEVICE_ID) == 2
        assert await count_queued_download_jobs(database) == 1

        await mark_download_job_failed(
            database,
            "job-2",
            error_code="CONVERSION_FAILED",
            error_message="ffmpeg exited 1",
            now=1_002,
        )
        assert await count_pending_download_jobs(database, DEVICE_ID) == 1


@pytest.mark.asyncio
async def test_acknowledge_uses_earlier_expiry_and_is_idempotent(
    tmp_path: Path,
) -> None:
    async with _database(tmp_path) as database:
        await create_download_job(database, _job("job-1"))
        await mark_download_job_ready(
            database,
            "job-1",
            output_path="/cache/downloads/job-1.mp4",
            extension="mp4",
            size_bytes=42,
            ready_at=1_000,
            expires_at=90_000,
        )

        assert await acknowledge_download_job(
            database, "job-1", acked_at=1_100, expires_at=2_000
        )
        job = await get_download_job(database, "job-1")
        assert job is not None
        assert job.acked_at == 1_100
        assert job.expires_at == 2_000

        assert await acknowledge_download_job(
            database, "job-1", acked_at=1_200, expires_at=5_000
        )
        job = await get_download_job(database, "job-1")
        assert job is not None
        assert job.acked_at == 1_100
        assert job.expires_at == 2_000

        assert not await acknowledge_download_job(
            database, "missing", acked_at=1_200, expires_at=2_000
        )


@pytest.mark.asyncio
async def test_expire_and_recover_clear_output_paths(tmp_path: Path) -> None:
    async with _database(tmp_path) as database:
        await create_download_job(database, _job("ready-1"))
        await mark_download_job_ready(
            database,
            "ready-1",
            output_path="/cache/downloads/ready-1.mp4",
            extension="mp4",
            size_bytes=42,
            ready_at=1_000,
            expires_at=1_500,
        )
        await create_download_job(database, _job("running-1", dedup_key="dedup-2"))

        assert await list_download_output_paths(database) == [
            "/cache/downloads/ready-1.mp4"
        ]

        expired = await expire_due_download_jobs(database, now=1_500)
        assert [job.id for job in expired] == ["ready-1"]
        assert expired[0].output_path == "/cache/downloads/ready-1.mp4"
        job = await get_download_job(database, "ready-1")
        assert job is not None
        assert job.status == "expired"
        assert job.output_path is None

        recovered = await recover_interrupted_download_jobs(database, now=1_600)
        assert [job.id for job in recovered] == ["running-1"]
        job = await get_download_job(database, "running-1")
        assert job is not None
        assert job.status == "failed"
        assert job.error_code == "SERVER_RESTART"
        assert job.progress is None

        assert await list_download_output_paths(database) == []


@pytest.mark.asyncio
async def test_revoking_device_cascades_its_download_jobs(tmp_path: Path) -> None:
    async with _database(tmp_path) as database:
        await create_download_job(database, _job("job-1"))

        assert await delete_paired_device(database, DEVICE_ID)

        assert await get_download_job(database, "job-1") is None
