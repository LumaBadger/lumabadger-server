"""Tests for download profile resolution and FFmpeg argument construction."""

from pathlib import Path

import pytest

from openvideo_server.media.downloads import (
    DownloadError,
    build_conversion_arguments,
    parse_progress_line,
    resolve_download_profile,
    source_fingerprint,
)
from openvideo_server.media.probe import MediaProbeResult, MediaStreamInfo


def _probe(*codecs: tuple[str, str]) -> MediaProbeResult:
    streams = [
        MediaStreamInfo(index=index, codec_type=codec_type, codec_name=codec_name)
        for index, (codec_type, codec_name) in enumerate(codecs)
    ]
    return MediaProbeResult(streams=streams)


def test_h264_aac_without_capabilities_remuxes() -> None:
    profile = resolve_download_profile(_probe(("video", "h264"), ("audio", "aac")))

    assert profile.container == "mp4"
    assert profile.extension == "mp4"
    assert profile.remux
    assert profile.video_codec == "h264"
    assert profile.audio_codec == "aac"
    assert profile.video_bitrate is None
    assert profile.key == "mp4:h264:aac:copy:copy"


def test_hevc_without_capabilities_transcodes_to_h264() -> None:
    profile = resolve_download_profile(_probe(("video", "hevc"), ("audio", "aac")))

    assert not profile.remux
    assert profile.video_codec == "h264"
    assert not profile.copy_video
    assert profile.copy_audio
    assert profile.video_bitrate == "5M"


def test_flv1_video_transcodes_to_h264() -> None:
    profile = resolve_download_profile(_probe(("video", "flv1"), ("audio", "mp3")))

    assert profile.container == "mp4"
    assert not profile.copy_video
    assert profile.video_codec == "h264"
    assert profile.copy_audio


def test_hevc_client_keeps_hevc_stream() -> None:
    profile = resolve_download_profile(
        _probe(("video", "hevc"), ("audio", "aac")),
        video_codecs={"hevc"},
    )

    assert profile.remux
    assert profile.video_codec == "hevc"


def test_incompatible_audio_transcodes_while_copying_video() -> None:
    profile = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "ac3")),
        audio_codecs={"aac"},
    )

    assert profile.copy_video
    assert not profile.copy_audio
    assert profile.audio_codec == "aac"
    assert not profile.remux


def test_audio_only_source_produces_m4a() -> None:
    profile = resolve_download_profile(_probe(("audio", "aac")))

    assert profile.audio_only
    assert profile.container == "m4a"
    assert profile.extension == "m4a"
    assert profile.video_codec is None
    assert profile.audio_codec == "aac"
    assert profile.key == "m4a:none:aac:encode:copy"


def test_audio_only_mp3_source_transcodes_to_aac() -> None:
    profile = resolve_download_profile(_probe(("audio", "mp3")))

    assert profile.audio_only
    assert not profile.copy_audio
    assert profile.audio_codec == "aac"


def test_no_streams_raises() -> None:
    with pytest.raises(DownloadError):
        resolve_download_profile(_probe())


def test_client_that_rejects_mp4_forces_transcode_profile() -> None:
    profile = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "aac")),
        containers={"mkv"},
    )

    assert not profile.copy_video
    assert profile.video_codec == "h264"


def test_quality_selects_transcode_bitrate_and_remux_ignores_it() -> None:
    low = resolve_download_profile(_probe(("video", "hevc")), quality="low")
    high = resolve_download_profile(_probe(("video", "hevc")), quality="high")
    assert low.video_bitrate == "2M"
    assert high.video_bitrate == "8M"
    assert low.key != high.key

    remuxed = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "aac")),
        quality="high",
    )
    assert remuxed.video_bitrate is None
    assert remuxed.key == "mp4:h264:aac:copy:copy"


def test_build_arguments_for_remux() -> None:
    profile = resolve_download_profile(_probe(("video", "h264"), ("audio", "aac")))
    arguments = build_conversion_arguments(
        profile,
        source_path=Path("/tmp/in.mkv"),
        output_path=Path("/tmp/out.mp4"),
        video_encoder="libx264",
    )

    assert arguments[:7] == (
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-hide_banner",
        "-i",
        "/tmp/in.mkv",
    )
    assert ("-map", "0:v:0") == arguments[7:9]
    assert "-c" in arguments and arguments[arguments.index("-c") + 1] == "copy"
    assert "-vf" not in arguments
    assert "-movflags" in arguments
    assert ("-f", "mp4") == arguments[arguments.index("-f") : arguments.index("-f") + 2]
    assert "-progress" in arguments
    assert arguments[-1] == "/tmp/out.mp4"


def test_build_arguments_for_videotoolbox_transcode() -> None:
    profile = resolve_download_profile(
        _probe(("video", "hevc"), ("audio", "ac3")),
        audio_codecs={"aac"},
    )
    arguments = build_conversion_arguments(
        profile,
        source_path="/tmp/in.mkv",
        output_path="/tmp/out.mp4",
        video_encoder="h264_videotoolbox",
    )

    assert "crop=trunc(iw/2)*2:trunc(ih/2)*2" in arguments
    assert "h264_videotoolbox" in arguments
    assert "-allow_sw" in arguments
    assert "yuv420p" in arguments
    assert ("-c:a", "aac") == arguments[
        arguments.index("-c:a") : arguments.index("-c:a") + 2
    ]
    assert "hvc1" not in arguments


def test_build_arguments_for_audio_only() -> None:
    profile = resolve_download_profile(_probe(("audio", "aac")))
    arguments = build_conversion_arguments(
        profile,
        source_path="/tmp/in.mkv",
        output_path="/tmp/out.m4a",
        video_encoder="libx264",
    )

    assert ("-map", "0:a:0") == arguments[7:9]
    assert "-vn" in arguments
    assert "-vf" not in arguments
    assert ("-c:a", "copy") == arguments[
        arguments.index("-c:a") : arguments.index("-c:a") + 2
    ]
    assert ("-f", "ipod") == arguments[
        arguments.index("-f") : arguments.index("-f") + 2
    ]


def test_temporary_part_output_has_explicit_muxer() -> None:
    profile = resolve_download_profile(_probe(("video", "h264"), ("audio", "aac")))
    arguments = build_conversion_arguments(
        profile,
        source_path="/tmp/in.mkv",
        output_path="/tmp/job.mp4.part",
        video_encoder="libx264",
    )

    assert arguments[-1] == "/tmp/job.mp4.part"
    assert arguments[arguments.index("-f") + 1] == "mp4"
    assert arguments.index("-f") < arguments.index("/tmp/job.mp4.part")


def test_progress_parsing() -> None:
    assert parse_progress_line("out_time_us=5000000", duration_seconds=10) == 0.5
    assert parse_progress_line("out_time_ms=10000000", duration_seconds=10) == 0.999
    assert parse_progress_line("out_time=00:00:05.000000", duration_seconds=10) == 0.5
    assert parse_progress_line("progress=end", duration_seconds=10) == 1.0
    assert parse_progress_line("out_time_us=5000000", duration_seconds=None) is None
    assert parse_progress_line("out_time_us=bad", duration_seconds=10) is None
    assert parse_progress_line("out_time_us=-1", duration_seconds=10) == 0.0


def test_source_fingerprint_tracks_size_and_mtime(tmp_path: Path) -> None:
    source = tmp_path / "media.mkv"
    source.write_bytes(b"content")
    first = source_fingerprint(source.stat())
    second = source_fingerprint(source.stat())
    assert first == second
    assert first.startswith("7:")
