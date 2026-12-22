"""Tests for asynchronous ffprobe integration."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from lumabadger_server.media import probe
from lumabadger_server.media.probe import MediaProbeResult, ProbeError, probe_media


class _FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes, returncode: int) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr


@pytest.fixture(autouse=True)
def _clear_probe_cache() -> None:
    probe._PROBE_CACHE.clear()


@pytest.mark.asyncio
async def test_probe_media_parses_video_audio_aspect_ratio_and_rotation() -> None:
    media_path = "/media/clip.mp4"
    output = b"""
    {
      "format": {"format_name": "mov,mp4,m4a", "duration": "12.5"},
      "streams": [
        {
          "index": 0,
          "codec_type": "video",
          "codec_name": "h264",
          "width": 1920,
          "height": 1080,
          "sample_aspect_ratio": "1:1",
          "display_aspect_ratio": "16:9",
          "side_data_list": [{"rotation": -90}]
        },
        {
          "index": 1,
          "codec_type": "audio",
          "codec_name": "aac",
          "sample_rate": "48000",
          "channels": 2,
          "channel_layout": "stereo"
        }
      ]
    }
    """
    process = _FakeProcess(output, b"", 0)
    create_process = AsyncMock(return_value=process)

    with patch("asyncio.create_subprocess_exec", create_process):
        result = await probe_media(media_path)

    assert isinstance(result, MediaProbeResult)
    assert result.duration_seconds == 12.5
    assert result.format_name == "mov,mp4,m4a"
    assert result.streams[0].codec_name == "h264"
    assert result.streams[0].aspect_ratio == pytest.approx(9 / 16)
    assert result.streams[0].rotation_degrees == -90
    assert result.streams[1].sample_rate == 48000
    create_process.assert_awaited_once_with(
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        media_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )


@pytest.mark.asyncio
async def test_probe_media_selects_primary_video_over_attached_picture() -> None:
    output = b"""
    {
      "format": {"format_name": "asf", "duration": "699.743"},
      "streams": [
        {
          "index": 0,
          "codec_type": "video",
          "codec_name": "mjpeg",
          "width": 1920,
          "height": 1080,
          "disposition": {"attached_pic": 1}
        },
        {
          "index": 1,
          "codec_type": "audio",
          "codec_name": "wmav2"
        },
        {
          "index": 2,
          "codec_type": "video",
          "codec_name": "wmv3",
          "width": 1920,
          "height": 1080,
          "disposition": {"attached_pic": 0}
        }
      ]
    }
    """

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=_FakeProcess(output, b"", 0)),
    ):
        result = await probe_media("/media/movie.wmv")

    assert result.streams[0].attached_pic is True
    assert result.streams[2].attached_pic is False
    primary = result.primary_video_stream()
    assert primary is not None
    assert primary.index == 2
    assert primary.codec_name == "wmv3"


@pytest.mark.asyncio
async def test_probe_media_uses_sample_aspect_ratio_when_display_ratio_missing() -> (
    None
):
    output = b"""
    {
      "streams": [{
        "index": 0,
        "codec_type": "video",
        "width": 720,
        "height": 576,
        "sample_aspect_ratio": "16:15"
      }]
    }
    """
    process = _FakeProcess(output, b"", 0)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        result = await probe_media("/media/clip.mpg")

    assert result.streams[0].aspect_ratio == pytest.approx(4 / 3)


@pytest.mark.asyncio
async def test_probe_media_reports_process_errors_and_logs_stderr(
    caplog: pytest.LogCaptureFixture,
) -> None:
    process = _FakeProcess(b"", b"invalid media: /private/media/clip.mp4", 1)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        with pytest.raises(ProbeError, match="could not inspect"):
            await probe_media("/private/media/clip.mp4")

    assert "invalid media" in caplog.text
    assert "<media>" in caplog.text
    assert all(
        "/private/media/clip.mp4" not in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_probe_media_reports_invalid_json() -> None:
    process = _FakeProcess(b"{not-json", b"", 0)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)):
        with pytest.raises(ProbeError, match="invalid media metadata"):
            await probe_media("/media/clip.mp4")


@pytest.mark.asyncio
async def test_probe_media_reports_missing_executable() -> None:
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError),
    ):
        with pytest.raises(ProbeError, match="executable was not found"):
            await probe_media("/media/clip.mp4")


@pytest.mark.asyncio
async def test_probe_media_caches_by_size_and_modification_time(
    tmp_path: Path,
) -> None:
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"media")
    output = b'{"format": {"format_name": "mp4"}, "streams": []}'
    create_process = AsyncMock(
        return_value=_FakeProcess(output, b"", 0),
    )

    with patch("asyncio.create_subprocess_exec", create_process):
        first = await probe_media(media_path)
        second = await probe_media(media_path)

        assert second is first
        assert create_process.await_count == 1

        media_path.write_bytes(b"changed media")
        await probe_media(media_path)

        assert create_process.await_count == 2


@pytest.mark.asyncio
async def test_probe_media_times_out_and_stops_ffprobe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    monkeypatch.setattr(probe, "PROBE_TIMEOUT_SECONDS", 0.01)

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    ):
        with pytest.raises(ProbeError, match="timed out"):
            await probe_media("/media/clip.mp4")

    assert process.killed
