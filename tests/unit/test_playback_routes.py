"""Tests for HLS playback HTTP routes."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

from lumabadger_server.config import AppConfig, NetworkConfig, SourceConfig
from lumabadger_server.main import create_app


class _FakeProcess:
    def __init__(self, stdout: bytes = b"", returncode: int | None = 0) -> None:
        self._stdout = stdout
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, b""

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

    def finish(self) -> None:
        self.returncode = 0
        self._stopped.set()

    async def wait(self) -> int:
        await self._stopped.wait()
        assert self.returncode is not None
        return self.returncode


_PROBE_OUTPUT = b"""
{
  "format": {"format_name": "mov,mp4,m4a", "duration": "14.25"},
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264"},
    {"index": 1, "codec_type": "audio", "codec_name": "aac"}
  ]
}
"""

_AUDIO_ONLY_PROBE_OUTPUT = b"""
{
  "format": {"format_name": "mov,mp4,m4a", "duration": "14.25"},
  "streams": [
    {"index": 0, "codec_type": "audio", "codec_name": "aac"}
  ]
}
"""


@pytest.mark.asyncio
async def test_playback_routes_start_serve_and_delete_hls_session(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="lumabadger_server.api.routes_playback")
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n"
            "#EXTINF:4.0,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (session_directory / "segment_00000.ts").write_bytes(b"segment-data")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            created = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id},
            )
            assert created.status_code == 201
            session = created.json()
            assert session["mode"] == "hls"

            playlist = await client.get(session["playlist_url"])
            media_playlist = await client.get(
                f"/api/v1/playback/{session['session_id']}/stream.m3u8"
            )
            segment = await client.get(
                f"/api/v1/playback/{session['session_id']}/segment_00000.ts"
            )
            ranged_segment = await client.get(
                f"/api/v1/playback/{session['session_id']}/segment_00000.ts",
                headers={"Range": "bytes=0-3"},
            )
            deleted = await client.delete(f"/api/v1/playback/{session['session_id']}")

    assert playlist.status_code == 200
    assert playlist.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    assert "stream.m3u8" in playlist.text
    assert media_playlist.status_code == 200
    assert "segment_00000.ts" in media_playlist.text
    assert segment.status_code == 200
    assert segment.content == b"segment-data"
    assert ranged_segment.status_code == 206
    assert ranged_segment.content == b"segm"
    assert deleted.status_code == 204
    assert not (tmp_path / "transcode" / session["session_id"]).exists()

    assert "HLS master playlist requested" in caplog.text
    assert "HLS master playlist served" in caplog.text
    assert "HLS media playlist requested" in caplog.text
    assert "HLS media playlist served" in caplog.text
    assert "HLS segment requested" in caplog.text
    assert "segment=segment_00000.ts" in caplog.text
    assert "range=none" in caplog.text
    assert "range=bytes=0-3" in caplog.text
    assert "HLS segment served" in caplog.text
    assert "bytes=12" in caplog.text


@pytest.mark.asyncio
async def test_media_playlist_is_served_before_transcode_completes(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)

        process = _RunningProcess()

        def publish_first_segment() -> None:
            (session_directory / "stream.m3u8").write_text(
                "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:4.0,\nsegment_00000.ts\n",
                encoding="utf-8",
            )

        def complete_transcode() -> None:
            (session_directory / "stream.m3u8").write_text(
                "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
                "#EXTINF:4.0,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
                encoding="utf-8",
            )
            process.finish()

        asyncio.get_running_loop().call_later(0.05, publish_first_segment)
        asyncio.get_running_loop().call_later(5.0, complete_transcode)
        return process

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            created = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id},
            )
            assert created.status_code == 201
            session = created.json()
            playlist = await client.get(session["playlist_url"])
            media_playlist = await client.get(
                f"/api/v1/playback/{session['session_id']}/stream.m3u8"
            )
            await client.delete(f"/api/v1/playback/{session['session_id']}")

    assert playlist.status_code == 200
    assert playlist.text.startswith("#EXTM3U")
    assert media_playlist.status_code == 200
    assert "segment_00000.ts" in media_playlist.text
    assert media_playlist.text.splitlines()[1] == "#EXT-X-START:TIME-OFFSET=0.0"
    assert "#EXT-X-ENDLIST" not in media_playlist.text


@pytest.mark.asyncio
async def test_playback_routes_require_pairing(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async with _unauth_client_for(app) as client:
        response = await client.post(
            "/api/v1/playback/session",
            json={"media_id": media_id},
        )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_playback_session_selects_direct_when_client_supports_media(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    create_process = AsyncMock(return_value=_FakeProcess(stdout=_PROBE_OUTPUT))

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "video_codecs": ["H264"],
                        "audio_codecs": ["AAC"],
                        "containers": [".MP4"],
                    },
                },
            )

    assert response.status_code == 201
    assert response.json() == {
        "mode": "direct",
        "stream_url": f"/api/v1/media/{media_id}/stream",
        "duration_seconds": 14.25,
        "resume_position_seconds": 0.0,
        "subtitle_tracks": [],
    }
    create_process.assert_awaited_once()


@pytest.mark.asyncio
async def test_mkv_hevc_uses_hls_and_tags_hvc1_despite_matching_capabilities(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mkv").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    probe_output = json.dumps(
        {
            "format": {"format_name": "matroska,webm", "duration": "10.0"},
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "hevc"},
                {"index": 1, "codec_type": "audio", "codec_name": "aac"},
            ],
        }
    ).encode()
    transcode_commands: list[tuple[str, ...]] = []

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=probe_output)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        transcode_commands.append(args)
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\ninit.mp4\n"
            "#EXTINF:4.0,\nseg_00000.m4s\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (session_directory / "init.mp4").write_bytes(b"init-data")
        (session_directory / "seg_00000.m4s").write_bytes(b"segment-data")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "video_codecs": ["hevc"],
                        "audio_codecs": ["aac"],
                        "containers": ["mkv"],
                    },
                },
            )
            assert response.status_code == 201
            session = response.json()
            assert session["mode"] == "hls"
            playlist = await client.get(session["playlist_url"])
            session_url = session["playlist_url"].rsplit("/", 1)[0]
            init_segment = await client.get(f"{session_url}/init.mp4")
            media_segment = await client.get(f"{session_url}/seg_00000.m4s")
            await client.delete(f"/api/v1/playback/{session['session_id']}")

    assert transcode_commands
    transcode_arguments = transcode_commands[0]
    assert transcode_arguments[transcode_arguments.index("-c") + 1] == "copy"
    assert transcode_arguments[transcode_arguments.index("-tag:v") + 1] == "hvc1"
    assert (
        transcode_arguments[transcode_arguments.index("-hls_segment_type") + 1]
        == "fmp4"
    )
    assert 'CODECS="hvc1,mp4a.40.2"' in playlist.text
    assert "#EXT-X-VERSION:7" in playlist.text
    assert init_segment.status_code == 200
    assert init_segment.headers["content-type"].startswith("video/mp4")
    assert media_segment.status_code == 200
    assert media_segment.headers["content-type"].startswith("video/mp4")
    assert media_segment.content == b"segment-data"


@pytest.mark.asyncio
async def test_playback_session_falls_back_to_hls_for_unsupported_codec(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "video_codecs": ["hevc"],
                        "audio_codecs": ["aac"],
                        "containers": ["mp4"],
                    },
                },
            )

    assert response.status_code == 201
    assert response.json()["mode"] == "hls"
    assert response.json()["playlist_url"].endswith("/master.m3u8")


@pytest.mark.asyncio
async def test_flv1_uses_hls_even_when_client_claims_flv_support(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.flv").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    probe_output = json.dumps(
        {
            "format": {"format_name": "flv", "duration": "10.0"},
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "flv1"},
                {"index": 1, "codec_type": "audio", "codec_name": "mp3"},
            ],
        }
    ).encode()

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=probe_output)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "video_codecs": ["flv1"],
                        "audio_codecs": ["mp3"],
                        "containers": ["flv"],
                    },
                },
            )

    assert response.status_code == 201
    assert response.json()["mode"] == "hls"
    assert response.json()["playlist_url"].endswith("/master.m3u8")


@pytest.mark.asyncio
async def test_audio_only_media_uses_audio_hls(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "audio.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    create_process = AsyncMock(
        return_value=_FakeProcess(stdout=_AUDIO_ONLY_PROBE_OUTPUT)
    )

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id},
            )

    assert response.status_code == 201
    body = response.json()
    assert body["mode"] == "hls"
    assert body["audio_only"] is True
    assert create_process.await_count >= 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "format_name", "codec_name", "container", "client_codec"),
    [
        ("track.m4a", "mov,mp4,m4a", "aac", "m4a", "aac"),
        ("track.mp3", "mp3", "mp3", "mp3", "mp3"),
        ("track.wav", "wav", "pcm_s16le", "wav", "pcm"),
        ("track.aac", "aac", "aac", "adts", "aac"),
        ("track.caf", "caf", "aac", "caf", "aac"),
        ("track.aiff", "aiff", "pcm_s16be", "aiff", "pcm"),
    ],
)
async def test_native_audio_formats_use_direct_play(
    tmp_path: Path,
    filename: str,
    format_name: str,
    codec_name: str,
    container: str,
    client_codec: str,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / filename).write_bytes(b"audio")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="music", name="Music", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("music").entries[0].id
    probe_output = json.dumps(
        {
            "format": {"format_name": format_name, "duration": "9.5"},
            "streams": [{"index": 0, "codec_type": "audio", "codec_name": codec_name}],
        }
    ).encode()
    create_process = AsyncMock(return_value=_FakeProcess(stdout=probe_output))

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "containers": [container],
                        "audio_codecs": [client_codec],
                    },
                },
            )

    assert response.status_code == 201
    body = response.json()
    assert body["mode"] == "direct"
    assert body["stream_url"] == f"/api/v1/media/{media_id}/stream"
    assert body["duration_seconds"] == 9.5
    create_process.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "format_name", "codec_name", "container"),
    [
        ("track.flac", "flac", "flac", "flac"),
        ("track.opus", "ogg", "opus", "ogg"),
    ],
)
async def test_flac_and_opus_transcode_when_client_cannot_play_natively(
    tmp_path: Path,
    filename: str,
    format_name: str,
    codec_name: str,
    container: str,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / filename).write_bytes(b"audio")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="music", name="Music", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("music").entries[0].id
    probe_output = json.dumps(
        {
            "format": {"format_name": format_name, "duration": "9.5"},
            "streams": [{"index": 0, "codec_type": "audio", "codec_name": codec_name}],
        }
    ).encode()

    async def fake_create_process(*args: str, **kwargs: object) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=probe_output)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            response = await client.post(
                "/api/v1/playback/session",
                json={
                    "media_id": media_id,
                    "client_capabilities": {
                        "containers": [container],
                        "audio_codecs": ["aac"],
                    },
                },
            )

    assert response.status_code == 201
    body = response.json()
    assert body["mode"] == "hls"
    assert body["audio_only"] is True
    assert body["playlist_url"].endswith("/master.m3u8")


@pytest.mark.asyncio
async def test_playback_session_uses_shared_quality_enum(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    create_process = AsyncMock(return_value=_FakeProcess(stdout=_PROBE_OUTPUT))

    with patch("asyncio.create_subprocess_exec", create_process):
        async with _client_for(app) as client:
            accepted = [
                await client.post(
                    "/api/v1/playback/session",
                    json={
                        "media_id": media_id,
                        "quality": quality,
                        "client_capabilities": {
                            "video_codecs": ["h264"],
                            "audio_codecs": ["aac"],
                            "containers": ["mp4"],
                        },
                    },
                )
                for quality in ("480p", "720p", "1080p")
            ]
            rejected = [
                await client.post(
                    "/api/v1/playback/session",
                    json={"media_id": media_id, "quality": quality},
                )
                for quality in ("low", "medium", "high", "auto", "4k", "bogus")
            ]

    assert [response.status_code for response in accepted] == [201] * 3
    assert [response.json()["mode"] for response in accepted] == ["direct"] * 3
    assert [response.status_code for response in rejected] == [422] * 6


@pytest.mark.asyncio
async def test_playback_session_status_reports_completion_and_keepalive(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
            "#EXTINF:4.0,\nsegment_00000.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (session_directory / "segment_00000.ts").write_bytes(b"segment-data")
        return _FakeProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            created = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id, "start_seconds": 2.5},
            )
            assert created.status_code == 201
            session_id = created.json()["session_id"]

            status_response = await client.get(f"/api/v1/playback/{session_id}")
            for _ in range(100):
                if status_response.json()["state"] == "completed":
                    break
                await asyncio.sleep(0.01)
                status_response = await client.get(f"/api/v1/playback/{session_id}")

            session = app.state.session_manager._sessions[session_id]
            old_access = time.monotonic() - 10
            session.last_accessed = old_access
            keepalive = await client.get(f"/api/v1/playback/{session_id}")
            missing = await client.get("/api/v1/playback/unknown")

            assert session.last_accessed > old_access
            await client.delete(f"/api/v1/playback/{session_id}")

    assert status_response.status_code == 200
    status = status_response.json()
    assert status["session_id"] == session_id
    assert status["state"] == "completed"
    assert status["start_seconds"] == 2.5
    assert status["produced_seconds"] == 4.0
    assert status["target_duration"] == 4
    assert status["endlist"] is True
    assert status["expires_in_seconds"] >= 0
    assert status["error"] is None
    assert keepalive.status_code == 200
    assert keepalive.json()["expires_in_seconds"] == pytest.approx(290.0, abs=1.0)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_playback_session_status_reports_transcoding(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _RunningProcess | _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        session_directory = kwargs["cwd"]
        assert isinstance(session_directory, Path)
        (session_directory / "stream.m3u8").write_text(
            "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
            "#EXTINF:4.0,\nsegment_00000.ts\n",
            encoding="utf-8",
        )
        return _RunningProcess()

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            created = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id},
            )
            assert created.status_code == 201
            session_id = created.json()["session_id"]
            response = await client.get(f"/api/v1/playback/{session_id}")
            await client.delete(f"/api/v1/playback/{session_id}")

    assert response.status_code == 200
    status = response.json()
    assert status["state"] == "transcoding"
    assert status["produced_seconds"] == 4.0
    assert status["target_duration"] == 4
    assert status["endlist"] is False
    assert status["expires_in_seconds"] > 0


@pytest.mark.asyncio
async def test_playback_playlist_failure_reports_the_ffmpeg_stderr_tail(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"media")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
        transcode_root=tmp_path / "transcode",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id

    async def fake_create_process(
        *args: str,
        **kwargs: object,
    ) -> _FakeProcess:
        if Path(args[0]).name == "ffprobe":
            return _FakeProcess(stdout=_PROBE_OUTPUT)
        if "-encoders" in args:
            return _FakeProcess(stdout=b"libx264")
        return _FailingProcess(
            stderr=b"Invalid data found when processing input",
            returncode=1,
        )

    with patch(
        "asyncio.create_subprocess_exec",
        AsyncMock(side_effect=fake_create_process),
    ):
        async with _client_for(app) as client:
            created = await client.post(
                "/api/v1/playback/session",
                json={"media_id": media_id},
            )
            assert created.status_code == 201
            session_id = created.json()["session_id"]
            response = await client.get(f"/api/v1/playback/{session_id}/stream.m3u8")
            status = await client.get(f"/api/v1/playback/{session_id}")

    assert response.status_code == 502
    assert "Invalid data found when processing input" in response.text
    assert status.json()["state"] == "failed"
    assert "Invalid data found when processing input" in status.json()["error"]


class _FailingProcess(_FakeProcess):
    def __init__(self, stderr: bytes = b"", returncode: int = 1) -> None:
        super().__init__(returncode=returncode)
        self._stderr = stderr

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"", self._stderr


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
