"""Tests for download profile resolution and FFmpeg argument construction."""

from pathlib import Path

import pytest

from lumabadger_server.media.downloads import (
    DownloadError,
    build_conversion_arguments,
    parse_progress_line,
    resolve_download_profile,
    source_fingerprint,
)
from lumabadger_server.media.probe import MediaProbeResult, MediaStreamInfo


def _probe(
    *codecs: tuple[str, str],
    width: int | None = None,
    height: int | None = None,
    format_name: str | None = None,
) -> MediaProbeResult:
    streams = [
        MediaStreamInfo(
            index=index,
            codec_type=codec_type,
            codec_name=codec_name,
            width=width if codec_type == "video" else None,
            height=height if codec_type == "video" else None,
        )
        for index, (codec_type, codec_name) in enumerate(codecs)
    ]
    return MediaProbeResult(format_name=format_name, streams=streams)


def test_h264_aac_without_capabilities_remuxes() -> None:
    profile = resolve_download_profile(_probe(("video", "h264"), ("audio", "aac")))

    assert profile.container == "mp4"
    assert profile.extension == "mp4"
    assert profile.remux
    assert profile.video_codec == "h264"
    assert profile.audio_codec == "aac"
    assert profile.video_bitrate is None
    assert profile.key == "mp4:h264:aac:copy:copy:original:none"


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
    assert profile.key == "m4a:none:aac:encode:copy:original:none"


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


def test_explicit_rendition_selects_bitrate_and_keeps_copy_when_within_cap() -> None:
    video_480 = resolve_download_profile(
        _probe(("video", "hevc"), width=1920, height=1080),
        quality="480p",
    )
    video_1080 = resolve_download_profile(
        _probe(("video", "hevc"), width=1920, height=1080),
        quality="1080p",
    )
    assert video_480.video_bitrate == "2M"
    assert video_1080.video_bitrate == "8M"
    assert video_480.key != video_1080.key

    remuxed = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "aac"), width=1920, height=1080),
        quality="1080p",
    )
    assert remuxed.video_bitrate is None
    assert remuxed.remux
    assert remuxed.key.endswith(":1080p:1080")


def test_copy_plan_when_source_is_already_client_compatible_mp4() -> None:
    profile = resolve_download_profile(
        _probe(
            ("video", "h264"),
            ("audio", "aac"),
            width=1920,
            height=1080,
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
        )
    )

    assert profile.mode == "copy"
    assert profile.rendition == "original"
    assert profile.target_max_height is None
    assert profile.output_height == 1080
    assert profile.remux


def test_remux_plan_when_compatible_streams_need_a_container_change() -> None:
    profile = resolve_download_profile(
        _probe(
            ("video", "h264"),
            ("audio", "aac"),
            width=1920,
            height=1080,
            format_name="matroska,webm",
        )
    )

    assert profile.mode == "remux"
    assert profile.copy_video
    assert profile.copy_audio


def test_downscale_plan_encodes_even_when_source_codecs_are_compatible() -> None:
    profile = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "aac"), width=1920, height=1080),
        quality="720p",
    )

    assert profile.mode == "encode"
    assert not profile.copy_video
    assert profile.copy_audio
    assert profile.rendition == "720p"
    assert profile.target_max_height == 720
    assert profile.output_height == 720
    assert profile.video_bitrate == "5M"


def test_equal_height_plan_copies_without_reencoding() -> None:
    profile = resolve_download_profile(
        _probe(
            ("video", "h264"),
            ("audio", "aac"),
            width=1280,
            height=720,
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
        ),
        quality="720p",
    )

    assert profile.mode == "copy"
    assert profile.rendition == "720p"
    assert profile.target_max_height == 720
    assert profile.output_height == 720
    assert profile.video_bitrate is None


def test_below_height_encode_uses_source_resolution_without_upscaling() -> None:
    profile = resolve_download_profile(
        _probe(("video", "hevc"), ("audio", "aac"), width=640, height=360),
        quality="720p",
    )

    assert profile.mode == "encode"
    assert profile.rendition == "720p"
    assert profile.target_max_height == 720
    assert profile.output_height == 360
    assert profile.video_bitrate == "5M"


def test_below_height_compatible_copy_keeps_source_resolution() -> None:
    profile = resolve_download_profile(
        _probe(
            ("video", "h264"),
            ("audio", "aac"),
            width=640,
            height=360,
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
        ),
        quality="480p",
    )

    assert profile.mode == "copy"
    assert profile.target_max_height == 480
    assert profile.output_height == 360


def test_audio_copy_while_video_is_encoded_for_rendition() -> None:
    profile = resolve_download_profile(
        _probe(("video", "flv1"), ("audio", "aac"), width=1280, height=720),
        quality="480p",
    )

    assert profile.mode == "encode"
    assert profile.copy_audio
    assert profile.audio_codec == "aac"
    assert profile.video_codec == "h264"
    assert profile.output_height == 480


def test_audio_incompatible_with_client_is_encoded_while_video_copies() -> None:
    profile = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "ac3"), width=640, height=360),
        audio_codecs={"aac"},
        quality="480p",
    )

    assert profile.copy_video
    assert not profile.copy_audio
    assert profile.audio_codec == "aac"
    assert profile.mode == "encode"

    arguments = build_conversion_arguments(
        profile,
        source_path="/tmp/in.mkv",
        output_path="/tmp/out.mp4",
        video_encoder="libx264",
    )
    codec_index = arguments.index("-c:v")
    assert arguments[codec_index + 1] == "copy"
    assert "-c:a" in arguments
    assert arguments[arguments.index("-c:a") + 1] == "aac"


def test_audio_only_media_ignores_explicit_quality() -> None:
    original = resolve_download_profile(_probe(("audio", "aac")))
    explicit = resolve_download_profile(_probe(("audio", "aac")), quality="1080p")

    assert explicit.audio_only
    assert explicit.rendition == "original"
    assert explicit.target_max_height is None
    assert explicit.output_height is None
    assert explicit.key == original.key


def test_no_quality_preserves_original_behavior() -> None:
    profile = resolve_download_profile(
        _probe(
            ("video", "h264"),
            ("audio", "aac"),
            width=1920,
            height=1080,
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
        ),
        quality=None,
    )

    assert profile.mode == "copy"
    assert profile.rendition == "original"
    assert profile.target_max_height is None
    assert profile.output_height == 1080
    assert profile.key == "mp4:h264:aac:copy:copy:original:1080"


def test_old_quality_values_are_rejected() -> None:
    for quality in ("low", "medium", "high"):
        with pytest.raises(DownloadError):
            resolve_download_profile(_probe(("video", "h264")), quality=quality)


def test_profile_identity_cannot_collide_across_renditions() -> None:
    probe = _probe(
        ("video", "h264"),
        ("audio", "aac"),
        width=640,
        height=360,
        format_name="mov,mp4,m4a,3gp,3g2,mj2",
    )
    profiles = [
        resolve_download_profile(probe),
        resolve_download_profile(probe, quality="480p"),
        resolve_download_profile(probe, quality="720p"),
        resolve_download_profile(probe, quality="1080p"),
    ]

    assert [profile.output_height for profile in profiles] == [360, 360, 360, 360]
    assert len({profile.key for profile in profiles}) == 4


def test_scale_filter_caps_height_and_preserves_aspect_ratio() -> None:
    profile = resolve_download_profile(
        _probe(("video", "h264"), ("audio", "aac"), width=1920, height=1080),
        quality="720p",
    )
    arguments = build_conversion_arguments(
        profile,
        source_path="/tmp/in.mkv",
        output_path="/tmp/out.mp4",
        video_encoder="libx264",
    )
    video_filter = arguments[arguments.index("-vf") + 1]

    assert video_filter == "scale=-2:min(ih\\,720),crop=trunc(iw/2)*2:trunc(ih/2)*2"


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
    assert ("-map", "0:V:0") == arguments[7:9]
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
