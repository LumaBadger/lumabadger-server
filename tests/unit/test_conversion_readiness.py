"""Tests for the conversion readiness probe."""

from pathlib import Path

from lumabadger_server.core import conversion_readiness
from lumabadger_server.core.conversion_readiness import (
    ConversionReadiness,
    probe_conversion_readiness,
)


def test_readiness_requires_ffmpeg_ffprobe_and_disk(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        conversion_readiness,
        "executable_available",
        lambda executable: True,
    )
    monkeypatch.setattr(
        conversion_readiness,
        "disk_space_available",
        lambda directory, buffer_percent: True,
    )

    readiness = probe_conversion_readiness(
        ffmpeg_executable="ffmpeg",
        ffprobe_executable="ffprobe",
        cache_directory=tmp_path,
        disk_buffer_percent=10,
    )

    assert readiness == ConversionReadiness(
        ffmpeg_available=True,
        ffprobe_available=True,
        disk_available=True,
    )
    assert readiness.ready is True


def test_readiness_is_not_ready_without_ffmpeg(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        conversion_readiness,
        "executable_available",
        lambda executable: executable != "ffmpeg",
    )
    monkeypatch.setattr(
        conversion_readiness,
        "disk_space_available",
        lambda directory, buffer_percent: True,
    )

    readiness = probe_conversion_readiness(
        ffmpeg_executable="ffmpeg",
        ffprobe_executable="ffprobe",
        cache_directory=tmp_path,
        disk_buffer_percent=10,
    )

    assert readiness.ready is False


def test_readiness_is_not_ready_without_disk_space(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        conversion_readiness,
        "executable_available",
        lambda executable: True,
    )
    monkeypatch.setattr(
        conversion_readiness,
        "disk_space_available",
        lambda directory, buffer_percent: False,
    )

    readiness = probe_conversion_readiness(
        ffmpeg_executable="ffmpeg",
        ffprobe_executable="ffprobe",
        cache_directory=tmp_path,
        disk_buffer_percent=10,
    )

    assert readiness.ready is False
