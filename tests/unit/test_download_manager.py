"""Tests for the background download manager."""

import asyncio
import sys
from pathlib import Path

import pytest

from lumabadger_server.config import DownloadConfig
from lumabadger_server.core.download_manager import (
    DEVICE_LIMIT,
    QUEUE_FULL,
    DownloadManager,
    DownloadRequest,
    DownloadRequestError,
    _redact_source_path,
)
from lumabadger_server.media.downloads import resolve_download_profile
from lumabadger_server.media.probe import MediaProbeResult, MediaStreamInfo
from lumabadger_server.storage.db import connect_database, initialize_database
from lumabadger_server.storage.repository import create_paired_device

DEVICE_ID = "device-1"


def _probe() -> MediaProbeResult:
    return MediaProbeResult(
        duration_seconds=10,
        streams=[
            MediaStreamInfo(index=0, codec_type="video", codec_name="h264"),
            MediaStreamInfo(index=1, codec_type="audio", codec_name="aac"),
        ],
    )


def _request(media_path: Path, *, media_id: str = "media-1") -> DownloadRequest:
    probe = _probe()
    return DownloadRequest(
        device_id=DEVICE_ID,
        media_id=media_id,
        media_path=media_path,
        source_stat=media_path.stat(),
        probe_result=probe,
        profile=resolve_download_profile(probe),
    )


def test_redact_source_path_removes_only_the_media_argument(tmp_path: Path) -> None:
    source_path = tmp_path / "Private Library" / "clip.mkv"
    command = [
        "ffmpeg",
        "-i",
        str(source_path),
        "-map",
        "0:V:0",
        f"{source_path}.part",
    ]

    redacted = _redact_source_path(command, source_path)

    assert str(source_path) not in redacted
    assert redacted == [
        "ffmpeg",
        "-i",
        "<media>",
        "-map",
        "0:V:0",
        f"{source_path}.part",
    ]


async def _manager(
    tmp_path: Path,
    *,
    config: DownloadConfig,
    runner=None,
) -> DownloadManager:
    database_path = tmp_path / "database.db"
    await initialize_database(database_path)
    async with connect_database(database_path) as database:
        await create_paired_device(
            database,
            device_id=DEVICE_ID,
            device_name="Test Device",
            client_token_hash="token-hash",
            paired_at=0,
        )
    return DownloadManager(
        config,
        database_path=database_path,
        cache_directory=tmp_path / "downloads",
        ffmpeg_executable=sys.executable,
        runner=runner,
    )


async def _write_output(
    ffmpeg_executable: str,
    job_id: str,
    profile,
    source_path: Path,
    output_path: Path,
    manager: DownloadManager,
    video_encoder: str,
) -> tuple[int, str]:
    output_path.write_bytes(b"converted")
    return 0, ""


async def _wait_for_status(
    manager: DownloadManager,
    job_id: str,
    status: str,
    *,
    timeout: float = 2.0,
):
    deadline = asyncio.get_running_loop().time() + timeout
    job = None
    while asyncio.get_running_loop().time() < deadline:
        job = await manager.get_job(DEVICE_ID, job_id)
        if job is not None and job.status == status:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job did not reach {status}: {job}")


@pytest.mark.asyncio
async def test_successful_conversion_creates_ready_artifact(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    manager = await _manager(
        tmp_path,
        config=DownloadConfig(conversion_sessions=1, queue_depth=2),
        runner=_write_output,
    )
    try:
        result = await manager.request_job(_request(source))
        assert result.created
        job = await _wait_for_status(manager, result.job.id, "ready")
        assert job.progress == 1.0
        assert job.output_path is not None
        assert Path(job.output_path).read_bytes() == b"converted"
        assert job.expires_at is not None
        assert job.size_bytes == len(b"converted")
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_duplicate_request_reuses_active_job(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    manager = await _manager(
        tmp_path,
        config=DownloadConfig(conversion_sessions=1, queue_depth=2),
        runner=_write_output,
    )
    try:
        first = await manager.request_job(_request(source))
        second = await manager.request_job(_request(source))
        assert first.created
        assert not second.created
        assert first.job.id == second.job.id
        assert len(await manager.list_jobs(DEVICE_ID)) == 1
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_queue_full_rejects_second_request(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    gate = asyncio.Event()

    async def blocking_runner(*args):
        await gate.wait()
        return await _write_output(*args)

    manager = await _manager(
        tmp_path,
        config=DownloadConfig(
            conversion_sessions=1,
            queue_depth=0,
            max_active_jobs_per_device=5,
        ),
        runner=blocking_runner,
    )
    try:
        await manager.request_job(_request(source))
        await asyncio.sleep(0.05)
        with pytest.raises(DownloadRequestError) as error:
            await manager.request_job(_request(source, media_id="media-2"))
        assert error.value.code == QUEUE_FULL
    finally:
        await manager.close()
        gate.set()


@pytest.mark.asyncio
async def test_device_limit_rejects_second_request(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    gate = asyncio.Event()

    async def blocking_runner(*args):
        await gate.wait()
        return await _write_output(*args)

    manager = await _manager(
        tmp_path,
        config=DownloadConfig(
            conversion_sessions=2,
            queue_depth=4,
            max_active_jobs_per_device=1,
        ),
        runner=blocking_runner,
    )
    try:
        await manager.request_job(_request(source))
        await asyncio.sleep(0.05)
        with pytest.raises(DownloadRequestError) as error:
            await manager.request_job(_request(source, media_id="media-2"))
        assert error.value.code == DEVICE_LIMIT
    finally:
        await manager.close()
        gate.set()


@pytest.mark.asyncio
async def test_failed_conversion_records_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")

    async def failing_runner(*args):
        return 1, "boom"

    manager = await _manager(
        tmp_path,
        config=DownloadConfig(conversion_sessions=1),
        runner=failing_runner,
    )
    try:
        result = await manager.request_job(_request(source))
        job = await _wait_for_status(manager, result.job.id, "failed")
        assert job.error_code == "CONVERSION_FAILED"
        assert job.error_message == "boom"
        assert "CONVERSION_FAILED" in caplog.text
        assert "boom" in caplog.text
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_acknowledge_moves_expiry_and_sweeper_removes_artifact(
    tmp_path: Path,
) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    manager = await _manager(
        tmp_path,
        config=DownloadConfig(conversion_sessions=1, ack_grace_seconds=60),
        runner=_write_output,
    )
    try:
        result = await manager.request_job(_request(source))
        ready = await _wait_for_status(manager, result.job.id, "ready")
        assert await manager.acknowledge(DEVICE_ID, ready.id)
        acked = await manager.get_job(DEVICE_ID, ready.id)
        assert acked is not None
        assert acked.acked_at is not None
        assert acked.expires_at is not None
        assert acked.expires_at < ready.expires_at

        async with connect_database(manager.database_path) as database:
            await database.execute(
                "UPDATE download_jobs SET expires_at = 0 WHERE id = ?",
                (ready.id,),
            )
            await database.commit()
        await manager.sweep_once()
        expired = await manager.get_job(DEVICE_ID, ready.id)
        assert expired is not None
        assert expired.status == "expired"
        assert not Path(ready.output_path).exists()
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_cancel_removes_artifact_and_marks_job(tmp_path: Path) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"source")
    manager = await _manager(
        tmp_path,
        config=DownloadConfig(conversion_sessions=1),
        runner=_write_output,
    )
    try:
        result = await manager.request_job(_request(source))
        ready = await _wait_for_status(manager, result.job.id, "ready")
        assert await manager.cancel(DEVICE_ID, ready.id)
        canceled = await manager.get_job(DEVICE_ID, ready.id)
        assert canceled is not None
        assert canceled.status == "canceled"
        assert not Path(ready.output_path).exists()
    finally:
        await manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("encode", "success"), [(True, True), (True, False), (False, False)]
)
async def test_retry_only_video_encode_once(
    tmp_path: Path, encode: bool, success: bool
) -> None:
    from dataclasses import replace

    from lumabadger_server.media.downloads import DownloadProfile

    attempts: list[str] = []

    async def runner(
        executable: str,
        job_id: str,
        profile: DownloadProfile,
        source: Path,
        output: Path,
        manager: DownloadManager,
        encoder: str,
    ) -> tuple[int, str]:
        attempts.append(encoder)
        assert not output.exists()
        output.write_bytes(encoder.encode())
        if success and len(attempts) == 2:
            return 0, ""
        return 1, "Cannot create compression session"

    source = tmp_path / "clip.mp4"
    source.write_bytes(b"source")
    request = _request(source)
    if encode:
        request = replace(
            request, profile=resolve_download_profile(_probe(), quality="480p")
        )
    manager = await _manager(tmp_path, config=DownloadConfig(), runner=runner)
    try:
        result = await manager.request_job(request)
        job = await _wait_for_status(
            manager, result.job.id, "ready" if success else "failed"
        )
        assert attempts == ["h264_videotoolbox"] + (["libx264"] if encode else [])
        if success:
            assert job.output_path and Path(job.output_path).read_bytes() == b"libx264"
    finally:
        await manager.close()


async def test_shutdown_waits_for_canceled_job_cleanup(tmp_path: Path) -> None:
    manager = await _manager(tmp_path, config=DownloadConfig())
    started = asyncio.Event()
    cleaning = asyncio.Event()
    finished = asyncio.Event()

    async def job() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await asyncio.sleep(0)
            finished.set()

    manager._tasks["job"] = asyncio.create_task(job())
    await started.wait()
    manager._stop_job("job")
    await cleaning.wait()
    await manager.close()
    assert finished.is_set()
