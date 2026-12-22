"""Tests for thumbnail extraction and caching."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from lumabadger_server.media import thumbnails
from lumabadger_server.media.thumbnails import (
    ThumbnailError,
    get_or_create_thumbnail,
)


class _FakeProcess:
    def __init__(self, stderr: bytes = b"", returncode: int = 0) -> None:
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"", self._stderr


@pytest.mark.asyncio
async def test_thumbnail_is_extracted_and_cached(tmp_path: Path) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")
    cache_directory = tmp_path / "cache"
    process = _FakeProcess()

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"jpeg-data")
        return process

    create_process = AsyncMock(side_effect=fake_create_process)
    with patch("asyncio.create_subprocess_exec", create_process):
        thumbnail_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            12.0,
            cache_directory=cache_directory,
            max_dimension=320,
        )
        cached_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            12.0,
            cache_directory=cache_directory,
            max_dimension=320,
        )

    assert thumbnail_path == cached_path
    assert thumbnail_path.is_file()
    assert thumbnail_path.read_bytes() == b"jpeg-data"
    assert len(thumbnail_path.parent.name) == 2
    assert create_process.await_count == 1
    process_call = create_process.await_args
    assert process_call is not None
    args = process_call.args
    assert args[args.index("-ss") + 1] == "1.200"
    assert args[args.index("-vf") + 1] == (
        "scale=w='min(320,iw)':h='min(320,ih)':force_original_aspect_ratio=decrease"
    )
    assert args[args.index("-map") + 1] == "0:V:0"


@pytest.mark.asyncio
async def test_audio_thumbnail_extracts_embedded_artwork(tmp_path: Path) -> None:
    media_path = tmp_path / "track.m4a"
    media_path.write_bytes(b"audio")
    calls: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        Path(args[-1]).write_bytes(b"embedded-artwork")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        thumbnail_path = await get_or_create_thumbnail(
            "audio-media-id",
            media_path,
            12.0,
            cache_directory=tmp_path / "cache",
            max_dimension=320,
            audio=True,
        )

    assert thumbnail_path.read_bytes() == b"embedded-artwork"
    assert len(calls) == 1
    assert "-ss" not in calls[0]
    assert calls[0][calls[0].index("-map") + 1] == "0:v:0"


@pytest.mark.asyncio
async def test_audio_thumbnail_uses_generic_image_without_embedded_artwork(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "track.mp3"
    media_path.write_bytes(b"audio")
    calls: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        if "lavfi" in args:
            Path(args[-1]).write_bytes(b"generic-artwork")
            return _FakeProcess()
        return _FakeProcess(stderr=b"no cover art", returncode=1)

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        thumbnail_path = await get_or_create_thumbnail(
            "audio-media-id",
            media_path,
            cache_directory=tmp_path / "cache",
            max_dimension=240,
            audio=True,
        )

    assert thumbnail_path.read_bytes() == b"generic-artwork"
    assert len(calls) == 2
    generic_call = calls[1]
    assert generic_call[generic_call.index("-f") + 1] == "lavfi"
    assert generic_call[generic_call.index("-i") + 1] == ("color=c=0x2E3440:s=240x240")


@pytest.mark.asyncio
async def test_audio_thumbnail_reports_generic_generation_failure(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "track.flac"
    media_path.write_bytes(b"audio")

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        return _FakeProcess(stderr=b"failure", returncode=1)

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        with pytest.raises(ThumbnailError, match="generic audio thumbnail"):
            await get_or_create_thumbnail(
                "audio-media-id",
                media_path,
                cache_directory=tmp_path / "cache",
                audio=True,
            )

    assert list((tmp_path / "cache").rglob(".lumabadger-*")) == []


@pytest.mark.asyncio
async def test_thumbnail_cache_invalidates_when_media_changes(tmp_path: Path) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")
    cache_directory = tmp_path / "cache"

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"jpeg-data")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        first_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
        )
        media_path.write_bytes(b"updated media")
        second_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
        )

    assert first_path != second_path
    assert first_path.is_file()
    assert second_path.is_file()


@pytest.mark.asyncio
async def test_thumbnail_cache_key_includes_max_dimension(tmp_path: Path) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")
    cache_directory = tmp_path / "cache"

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"jpeg-data")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    with patch("asyncio.create_subprocess_exec", create_process):
        large = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
            max_dimension=480,
        )
        small = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
            max_dimension=240,
        )

    assert large != small
    assert create_process.await_count == 2


@pytest.mark.asyncio
async def test_thumbnail_times_out_and_stops_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")

    class _HangingProcess:
        returncode = None

        def __init__(self) -> None:
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(60)
            return b"", b""

        def kill(self) -> None:
            self.killed = True

        async def wait(self) -> int:
            return 0

    process = _HangingProcess()
    monkeypatch.setattr(thumbnails, "THUMBNAIL_TIMEOUT_SECONDS", 0.01)

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    ):
        with pytest.raises(ThumbnailError, match="timed out"):
            await get_or_create_thumbnail(
                "opaque-media-id",
                media_path,
                cache_directory=tmp_path / "cache",
            )

    assert process.killed
    assert list((tmp_path / "cache").rglob(".lumabadger-*")) == []


@pytest.mark.asyncio
async def test_thumbnail_reports_ffmpeg_failure_and_cleans_temporary_file(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")
    process = _FakeProcess(
        stderr=f"decoder error: {media_path}".encode(),
        returncode=1,
    )
    create_process = AsyncMock(return_value=process)

    with patch("asyncio.create_subprocess_exec", create_process):
        with pytest.raises(ThumbnailError, match="Could not extract"):
            await get_or_create_thumbnail(
                "opaque-media-id",
                media_path,
                cache_directory=tmp_path / "cache",
            )

    assert "decoder error" in caplog.text
    assert "<media>" in caplog.text
    assert str(media_path) not in caplog.text
    assert list((tmp_path / "cache").rglob(".lumabadger-*")) == []


@pytest.mark.asyncio
async def test_thumbnail_reports_missing_media_and_executable(tmp_path: Path) -> None:
    media_path = tmp_path / "clip.mp4"
    with pytest.raises(ThumbnailError, match="Media file is unavailable"):
        await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=tmp_path / "cache",
        )

    media_path.write_bytes(b"media")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError),
    ):
        with pytest.raises(ThumbnailError, match="executable was not found"):
            await get_or_create_thumbnail(
                "opaque-media-id",
                media_path,
                cache_directory=tmp_path / "cache",
            )


@pytest.mark.asyncio
async def test_thumbnail_duration_provider_runs_only_on_cache_miss(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.avi"
    media_path.write_bytes(b"media")
    cache_directory = tmp_path / "cache"
    calls: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        Path(args[-1]).write_bytes(b"jpeg-data")
        return _FakeProcess()

    duration_provider = AsyncMock(return_value=20.0)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        first_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
            duration_provider=duration_provider,
        )
        second_path = await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=cache_directory,
            duration_provider=duration_provider,
        )

    assert first_path == second_path
    duration_provider.assert_awaited_once()
    assert len(calls) == 1
    assert calls[0][calls[0].index("-ss") + 1] == "2.000"


@pytest.mark.asyncio
async def test_thumbnail_duration_provider_skipped_for_audio(tmp_path: Path) -> None:
    media_path = tmp_path / "track.m4a"
    media_path.write_bytes(b"audio")

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"artwork")
        return _FakeProcess()

    duration_provider = AsyncMock(return_value=20.0)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        await get_or_create_thumbnail(
            "audio-media-id",
            media_path,
            cache_directory=tmp_path / "cache",
            audio=True,
            duration_provider=duration_provider,
        )

    duration_provider.assert_not_awaited()


@pytest.mark.asyncio
async def test_thumbnail_duration_provider_failure_falls_back_to_first_frame(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.avi"
    media_path.write_bytes(b"media")
    calls: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        Path(args[-1]).write_bytes(b"jpeg-data")
        return _FakeProcess()

    duration_provider = AsyncMock(return_value=None)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        await get_or_create_thumbnail(
            "opaque-media-id",
            media_path,
            cache_directory=tmp_path / "cache",
            duration_provider=duration_provider,
        )

    assert calls[0][calls[0].index("-ss") + 1] == "0.000"


@pytest.mark.asyncio
async def test_thumbnail_retries_from_first_frame_when_seek_has_no_frame(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.wmv"
    media_path.write_bytes(b"media")
    calls: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        calls.append(args)
        if "-ss" in args:
            return _FakeProcess()
        Path(args[-1]).write_bytes(b"frame-zero")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        thumbnail_path = await get_or_create_thumbnail(
            "seekless-media-id",
            media_path,
            10.0,
            cache_directory=tmp_path / "cache",
            max_dimension=320,
        )

    assert thumbnail_path.read_bytes() == b"frame-zero"
    assert len(calls) == 2
    assert "-ss" in calls[0]
    assert "-ss" not in calls[1]
    assert calls[1][calls[1].index("-map") + 1] == "0:V:0"
