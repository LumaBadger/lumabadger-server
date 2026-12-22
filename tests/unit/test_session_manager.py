"""Tests for HLS transcode session lifecycle."""

import asyncio
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest

import lumabadger_server.core.session_manager as session_manager_module
from lumabadger_server.config import PlaybackConfig
from lumabadger_server.core.session_manager import (
    HlsSession,
    HlsSessionManager,
    SessionNotFoundError,
    SessionNotReadyError,
    TranscodeError,
)


class _FakeProcess:
    def __init__(
        self,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int | None = 0,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def terminate(self) -> None:
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = -15
        return self.returncode


class _RunningProcess(_FakeProcess):
    def __init__(self) -> None:
        super().__init__(returncode=None)
        self._stopped = asyncio.Event()

    async def communicate(self) -> tuple[bytes, bytes]:
        await self._stopped.wait()
        return b"", b""

    def terminate(self) -> None:
        self.returncode = -15
        self._stopped.set()

    def kill(self) -> None:
        self.returncode = -9
        self._stopped.set()

    async def wait(self) -> int:
        await self._stopped.wait()
        assert self.returncode is not None
        return self.returncode


@pytest.mark.asyncio
async def test_hls_session_uses_videotoolbox_and_cleans_output(
    tmp_path: Path,
) -> None:
    transcode_root = tmp_path / "transcode"
    commands: list[tuple[tuple[str, ...], dict[str, object]]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append((args, kwargs))
        if "-encoders" in args:
            return _FakeProcess(stdout=b"h264_videotoolbox libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\nsegment_00000.ts\n",
            encoding="utf-8",
        )
        (session_directory / "segment_00000.ts").write_bytes(b"segment")
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), transcode_root)
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        await asyncio.sleep(0)

        assert session.video_encoder == "h264_videotoolbox"
        assert session.directory.is_dir()
        assert manager.get_playlist(session.id).startswith("#EXTM3U")
        assert manager.get_segment_path(
            session.id, "segment_00000.ts"
        ).read_bytes() == (b"segment")
        transcode_arguments = commands[1][0]
        assert (
            transcode_arguments[transcode_arguments.index("-c:v") + 1]
            == "h264_videotoolbox"
        )
        playlist_type_index = transcode_arguments.index("-hls_playlist_type")
        assert transcode_arguments[playlist_type_index + 1] == "event"
        video_filter_index = transcode_arguments.index("-vf")
        assert (
            transcode_arguments[video_filter_index + 1]
            == "crop=trunc(iw/2)*2:trunc(ih/2)*2"
        )
        list_size_index = transcode_arguments.index("-hls_list_size")
        assert transcode_arguments[list_size_index + 1] == "0"
        keyframe_index = transcode_arguments.index("-force_key_frames")
        assert transcode_arguments[keyframe_index + 1] == "expr:gte(t,n_forced*4)"
        map_index = transcode_arguments.index("-map")
        assert transcode_arguments[map_index + 1] == "0:V:0"
        assert "-tag:v" not in transcode_arguments
        assert "CODECS=" not in manager.get_playlist(session.id)

        await manager.close_session(session.id)

    assert not session.directory.exists()
    with pytest.raises(SessionNotFoundError):
        manager.get_playlist(session.id)


@pytest.mark.asyncio
async def test_hls_ffmpeg_arguments_log_redacts_media_path(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    media_path = tmp_path / "private-library" / "movie.mp4"
    media_path.parent.mkdir()
    media_path.write_bytes(b"media")

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"h264_videotoolbox libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), tmp_path / "transcode")
    with (
        caplog.at_level(
            logging.DEBUG,
            logger="lumabadger_server.core.session_manager",
        ),
        patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(side_effect=fake_create_process),
        ),
    ):
        session = await manager.start_session(media_path)
        await asyncio.sleep(0)
        await manager.close_session(session.id)

    assert "<media>" in caplog.text
    assert str(media_path) not in caplog.text


@pytest.mark.asyncio
async def test_audio_only_session_skips_video_encoder_selection(
    tmp_path: Path,
) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), tmp_path / "transcode")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "song.flac",
            audio_only=True,
            remux=True,
            source_audio_codec="flac",
        )
        await asyncio.sleep(0)

        assert session.video_encoder == "none"
        assert session.audio_only is True
        assert session.remux is False
        assert len(commands) == 1
        assert "-encoders" not in commands[0]
        assert "-c:v" not in commands[0]
        assert "-vn" in commands[0]
        await manager.close_all()


@pytest.mark.asyncio
async def test_idle_cleanup_survives_unexpected_cleanup_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = PlaybackConfig(hardware_acceleration=False)
    manager = HlsSessionManager(config, tmp_path / "transcode")
    expired_at = time.monotonic() - config.session_idle_timeout_seconds - 1
    manager._sessions = {
        session_id: cast(HlsSession, SimpleNamespace(last_accessed=expired_at))
        for session_id in ("first", "second")
    }
    closed: list[str] = []
    continued = asyncio.Event()

    async def fake_close_session(session_id: str) -> None:
        closed.append(session_id)
        if len(closed) == 1:
            raise RuntimeError("unexpected cleanup failure")

    async def fake_enforce_quota() -> None:
        continued.set()

    monkeypatch.setattr(manager, "close_session", fake_close_session)
    monkeypatch.setattr(manager, "_enforce_transcode_quota", fake_enforce_quota)
    monkeypatch.setattr(
        session_manager_module,
        "IDLE_CLEANUP_INTERVAL_SECONDS",
        0,
    )

    with caplog.at_level(
        logging.WARNING,
        logger="lumabadger_server.core.session_manager",
    ):
        cleanup_task = asyncio.create_task(manager._idle_cleanup_loop())
        await asyncio.wait_for(continued.wait(), timeout=1)
        cleanup_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cleanup_task

    assert closed == ["first", "second"]
    assert "Could not clean up idle session first" in caplog.text


@pytest.mark.asyncio
async def test_hls_master_playlist_reports_scaled_resolution(
    tmp_path: Path,
) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "movie.mp4",
            quality="720p",
            width=1920,
            height=1080,
        )
        playlist = manager.get_playlist(session.id)
        assert "RESOLUTION=1280x720" in playlist
        video_filter_index = commands[0].index("-vf")
        assert "scale=-2:min(ih\\,720)" in commands[0][video_filter_index + 1]
        await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_rejects_start_when_disk_is_low(
    tmp_path: Path,
) -> None:
    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with (
        patch(
            "lumabadger_server.core.session_manager.disk_space_available",
            return_value=False,
        ),
        pytest.raises(TranscodeError, match="disk space"),
    ):
        await manager.start_session(tmp_path / "movie.mp4")
    await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_rejects_start_when_transcode_quota_is_full(
    tmp_path: Path,
) -> None:
    transcode_root = tmp_path / "transcode"
    transcode_root.mkdir()
    with (transcode_root / "leftover.ts").open("wb") as file:
        file.truncate(1024**3)
    manager = HlsSessionManager(
        PlaybackConfig(
            hardware_acceleration=False,
            transcode_cache_quota_gb=1,
        ),
        transcode_root,
    )
    with pytest.raises(TranscodeError, match="quota"):
        await manager.start_session(tmp_path / "movie.mp4")
    await manager.close_all()


@pytest.mark.asyncio
async def test_hls_quota_enforcement_stops_least_recent_session(
    tmp_path: Path,
) -> None:
    transcode_root = tmp_path / "transcode"

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _RunningProcess()

    manager = HlsSessionManager(
        PlaybackConfig(
            hardware_acceleration=False,
            transcode_cache_quota_gb=1,
        ),
        transcode_root,
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        oldest = await manager.start_session(tmp_path / "one.mp4")
        newest = await manager.start_session(tmp_path / "two.mp4")
        for session in (oldest, newest):
            with (session.directory / "segment_00000.ts").open("wb") as file:
                file.truncate(600 * 1024**2)
        oldest.last_accessed = 1.0
        newest.last_accessed = 2.0

        await manager._enforce_transcode_quota()

        assert not oldest.directory.exists()
        assert newest.directory.exists()
        await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_falls_back_to_libx264_when_videotoolbox_is_unavailable(
    tmp_path: Path,
) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), tmp_path / "transcode")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        await asyncio.sleep(0)
        assert session.video_encoder == "libx264"
        assert commands[1][commands[1].index("-c:v") + 1] == "libx264"
        await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_reports_not_ready_and_invalid_segment(
    tmp_path: Path,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        return _FakeProcess(returncode=None)

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        with pytest.raises(SessionNotReadyError):
            manager.get_media_playlist(session.id)
        with pytest.raises(SessionNotFoundError):
            manager.get_segment_path(session.id, "../secret.ts")
        await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_falls_back_when_hardware_encoder_fails(
    tmp_path: Path,
) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"h264_videotoolbox libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        if "h264_videotoolbox" in args:
            return _FakeProcess(
                stderr=b"cannot create compression session",
                returncode=1,
            )
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n",
            encoding="utf-8",
        )
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), tmp_path / "transcode")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        assert session.video_encoder == "libx264"
        assert manager.get_playlist(session.id).startswith("#EXTM3U")
        assert "h264_videotoolbox" in commands[1]
        assert "libx264" in commands[2]
        await manager.close_all()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("height", "quality", "copy_video"),
    [
        (2160, "480p", False),
        (1080, "720p", False),
        (720, "1080p", True),
        (720, "720p", True),
        (None, "720p", False),
        (0, "480p", False),
        (2160, None, True),
    ],
)
async def test_hls_remux_respects_height_ceiling(
    tmp_path: Path, height: int | None, quality: str | None, copy_video: bool
) -> None:
    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False), tmp_path / "transcode"
    )
    with patch("asyncio.create_subprocess_exec", return_value=_FakeProcess()) as spawn:
        session = await manager.start_session(
            tmp_path / "movie.mkv",
            remux=True,
            quality=quality,
            height=height,
            source_video_codec="hevc" if height == 2160 else "h264",
            source_audio_codec="aac",
        )
        try:
            args = spawn.call_args.args
            assert session.remux is copy_video
            if copy_video:
                assert args[args.index("-c") + 1] == "copy"
                assert "-vf" not in args
            else:
                assert quality is not None
                assert args[args.index("-c:v") + 1] == "libx264"
                assert (
                    f"scale=-2:min(ih\\,{quality[:-1]})" in args[args.index("-vf") + 1]
                )
        finally:
            await manager.close_all()


@pytest.mark.asyncio
async def test_hevc_remux_tags_hvc1_and_declares_codecs(tmp_path: Path) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(PlaybackConfig(), tmp_path / "transcode")
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "movie.mkv",
            remux=True,
            source_video_codec="hevc",
            source_audio_codec="aac",
        )
        transcode_arguments = commands[0]
        assert session.video_encoder == "copy"
        assert "-c" in transcode_arguments
        assert transcode_arguments[transcode_arguments.index("-c") + 1] == "copy"
        tag_index = transcode_arguments.index("-tag:v")
        assert transcode_arguments[tag_index + 1] == "hvc1"
        assert 'CODECS="hvc1,mp4a.40.2"' in manager.get_playlist(session.id)
        assert "#EXT-X-VERSION:7" in manager.get_playlist(session.id)
        assert (
            transcode_arguments[transcode_arguments.index("-hls_segment_type") + 1]
            == "fmp4"
        )
        assert "seg_%05d.m4s" in transcode_arguments
        await manager.close_all()


@pytest.mark.asyncio
async def test_hevc_encode_tags_hvc1_and_declares_codecs(tmp_path: Path) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False, preferred_video_codec="hevc"),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "movie.mp4",
            source_video_codec="h264",
            source_audio_codec="aac",
        )
        transcode_arguments = commands[0]
        assert session.video_encoder == "libx265"
        assert transcode_arguments[transcode_arguments.index("-c:v") + 1] == "libx265"
        tag_index = transcode_arguments.index("-tag:v")
        assert transcode_arguments[tag_index + 1] == "hvc1"
        assert 'CODECS="hvc1,mp4a.40.2"' in manager.get_playlist(session.id)
        assert "#EXT-X-VERSION:7" in manager.get_playlist(session.id)
        assert (
            transcode_arguments[transcode_arguments.index("-hls_segment_type") + 1]
            == "fmp4"
        )
        assert "seg_%05d.m4s" in transcode_arguments
        await manager.close_all()


@pytest.mark.asyncio
async def test_closing_running_session_does_not_log_transcode_failure(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        return _RunningProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        with caplog.at_level(
            logging.ERROR,
            logger="lumabadger_server.core.session_manager",
        ):
            await manager.close_session(session.id)

    assert session.error is None
    assert "failed with exit code" not in caplog.text


@pytest.mark.asyncio
async def test_wait_for_playlist_start_returns_for_partial_playlist(
    tmp_path: Path,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:4.0,\nsegment_00000.ts\n",
            encoding="utf-8",
        )
        return _RunningProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        await manager.wait_for_playlist_start(session.id, timeout_seconds=1)
        playlist = manager.get_media_playlist(session.id)
        assert "#EXT-X-ENDLIST" not in playlist
        assert playlist.splitlines()[1] == "#EXT-X-START:TIME-OFFSET=0.0"
        await manager.close_all()


@pytest.mark.asyncio
async def test_media_playlist_keeps_existing_start_offset(tmp_path: Path) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-START:TIME-OFFSET=0.0\n#EXTINF:4.0,\nsegment_00000.ts\n",
            encoding="utf-8",
        )
        return _RunningProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        playlist = manager.get_media_playlist(session.id)
        assert playlist.count("#EXT-X-START:") == 1
        await manager.close_all()


@pytest.mark.asyncio
async def test_wait_for_playlist_start_times_out_without_segments(
    tmp_path: Path,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        return _RunningProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        with pytest.raises(SessionNotReadyError):
            await manager.wait_for_playlist_start(session.id, timeout_seconds=0.01)
        await manager.close_all()


@pytest.mark.asyncio
async def test_wait_for_playlist_start_rejects_finished_empty_playlist(
    tmp_path: Path,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n",
            encoding="utf-8",
        )
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "movie.mp4")
        with pytest.raises(TranscodeError):
            await manager.wait_for_playlist_start(session.id)
        await manager.close_all()


@pytest.mark.asyncio
async def test_hls_session_does_not_serve_partial_output_after_failure(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    media_path = tmp_path / "private" / "movie.mp4"
    media_path.parent.mkdir()
    media_path.write_bytes(b"media")

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        (session_directory / "segment_00000.ts").write_bytes(b"partial")
        return _FakeProcess(
            stderr=f"transcode failed: {media_path}".encode(),
            returncode=1,
        )

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with (
        caplog.at_level(
            logging.ERROR,
            logger="lumabadger_server.core.session_manager",
        ),
        patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(side_effect=fake_create_process),
        ),
    ):
        session = await manager.start_session(media_path)
        assert session.monitor_task is not None
        await session.monitor_task
        with pytest.raises(TranscodeError):
            manager.get_playlist(session.id)
        with pytest.raises(TranscodeError):
            manager.get_segment_path(session.id, "segment_00000.ts")
        await manager.close_all()

    assert "transcode failed" in caplog.text
    assert "<media>" in caplog.text
    assert str(media_path) not in caplog.text


@pytest.mark.asyncio
async def test_unknown_duration_resume_seeks_after_input(tmp_path: Path) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXTINF:4.000000,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (session_directory / "segment_00000.ts").write_bytes(b"segment")
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "clip.wmv",
            start_seconds=2.0,
        )
        assert session.monitor_task is not None
        await session.monitor_task
        await manager.close_all()

    assert len(commands) == 1
    arguments = commands[0]
    assert arguments.index("-ss") > arguments.index("-i")


@pytest.mark.asyncio
async def test_resume_falls_back_to_output_seek_when_input_seek_is_empty(
    tmp_path: Path,
) -> None:
    commands: list[tuple[str, ...]] = []

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        arguments = list(args)
        input_index = arguments.index("-i")
        seek_index = arguments.index("-ss") if "-ss" in arguments else None
        if seek_index is not None and seek_index < input_index:
            (session_directory / "stream.m3u8").write_text(
                "#EXTM3U\n#EXTINF:0.000000,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
                encoding="utf-8",
            )
            (session_directory / "segment_00000.ts").write_bytes(b"")
        else:
            (session_directory / "stream.m3u8").write_text(
                "#EXTM3U\n#EXTINF:4.000000,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
                encoding="utf-8",
            )
            (session_directory / "segment_00000.ts").write_bytes(b"segment")
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(
            tmp_path / "clip.wmv",
            start_seconds=2.0,
            duration_seconds=10.0,
        )
        assert session.monitor_task is not None
        await session.monitor_task
        playlist = manager.get_media_playlist(session.id)
        await manager.close_all()

    assert len(commands) == 2
    first_arguments, second_arguments = commands
    assert first_arguments.index("-ss") < first_arguments.index("-i")
    assert second_arguments.index("-ss") > second_arguments.index("-i")
    assert "#EXTINF:4.000000" in playlist


@pytest.mark.asyncio
async def test_failed_transcode_reports_a_bounded_stderr_tail(tmp_path: Path) -> None:
    stderr = b"x" * 4_000 + b"Invalid data found when processing input"

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        return _FakeProcess(stderr=stderr, returncode=1)

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        session = await manager.start_session(tmp_path / "clip.mp4")
        assert session.monitor_task is not None
        await session.monitor_task
        status = manager.get_session_status(session.id)
        await manager.close_all()

    assert status.state == "failed"
    assert status.error is not None
    assert "Invalid data found when processing input" in status.error
    assert len(status.error) < 700


@pytest.mark.asyncio
async def test_session_logs_parameters_command_and_completion(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXTINF:4.000000,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        return _FakeProcess()

    manager = HlsSessionManager(
        PlaybackConfig(hardware_acceleration=False),
        tmp_path / "transcode",
    )
    with caplog.at_level(logging.INFO, logger="lumabadger_server.core.session_manager"):
        with patch(
            "asyncio.create_subprocess_exec",
            AsyncMock(side_effect=fake_create_process),
        ):
            session = await manager.start_session(tmp_path / "clip.mp4")
            assert session.monitor_task is not None
            await session.monitor_task
            await manager.wait_for_playlist_start(session.id)
            await manager.close_all()

    messages = [record.getMessage() for record in caplog.records]
    assert any("Started HLS session" in message for message in messages)
    assert any("ffmpeg command" in message for message in messages)
    assert any("first segment" in message for message in messages)
    assert any("completed" in message for message in messages)
    assert all(str(tmp_path / "clip.mp4") not in message for message in messages)
