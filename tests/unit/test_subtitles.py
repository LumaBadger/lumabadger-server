"""Tests for subtitle extraction and WebVTT caching."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from lumabadger_server.media.subtitles import (
    SubtitleError,
    convert_subtitle_to_webvtt,
)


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
async def test_subtitle_conversion_uses_global_stream_index_and_caches(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.mkv"
    media_path.write_bytes(b"media")
    cache_directory = tmp_path / "subtitles"

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n")
        return _FakeProcess()

    create_process = AsyncMock(side_effect=fake_create_process)
    with patch("asyncio.create_subprocess_exec", create_process):
        first_path = await convert_subtitle_to_webvtt(
            "opaque-media-id",
            media_path,
            3,
            cache_directory=cache_directory,
        )
        cached_path = await convert_subtitle_to_webvtt(
            "opaque-media-id",
            media_path,
            3,
            cache_directory=cache_directory,
        )

    assert first_path == cached_path
    assert first_path.read_bytes().startswith(b"WEBVTT")
    assert create_process.await_count == 1
    call = create_process.await_args
    assert call is not None
    assert call.args[call.args.index("-map") + 1] == "0:3"


@pytest.mark.asyncio
async def test_subtitle_conversion_reports_failure_and_cleans_temporary_file(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.mkv"
    media_path.write_bytes(b"media")
    process = _FakeProcess(stderr=b"unsupported subtitle codec", returncode=1)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        with pytest.raises(SubtitleError, match="Could not convert"):
            await convert_subtitle_to_webvtt(
                "opaque-media-id",
                media_path,
                2,
                cache_directory=tmp_path / "subtitles",
            )

    assert list((tmp_path / "subtitles").rglob(".lumabadger-*")) == []


@pytest.mark.asyncio
async def test_subtitle_conversion_rejects_non_webvtt_output(tmp_path: Path) -> None:
    media_path = tmp_path / "clip.mkv"
    media_path.write_bytes(b"media")

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        Path(args[-1]).write_bytes(b"not a subtitle")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        with pytest.raises(SubtitleError, match="valid WebVTT"):
            await convert_subtitle_to_webvtt(
                "opaque-media-id",
                media_path,
                1,
                cache_directory=tmp_path / "subtitles",
            )
