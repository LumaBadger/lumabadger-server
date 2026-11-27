"""Tests for managed helper binary resolution and installation."""

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from openvideo_server.media import binaries


def _archive(name: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(name, content)
    return buffer.getvalue()


def test_current_architecture_maps_machine_names() -> None:
    assert binaries.current_architecture("arm64") == "arm64"
    assert binaries.current_architecture("aarch64") == "arm64"

    for machine in ("x86_64", "amd64"):
        with pytest.raises(binaries.BinaryError, match="Apple Silicon"):
            binaries.current_architecture(machine)

    with pytest.raises(binaries.BinaryError):
        binaries.current_architecture("ppc")


def test_manifest_covers_supported_architecture() -> None:
    assert set(binaries.FFMPEG_RELEASE.downloads) == {"arm64"}
    downloads = binaries.downloads_for("arm64")
    assert set(downloads) == {"ffmpeg", "ffprobe"}
    for download in downloads.values():
        assert download.url.endswith(".zip")
        assert len(download.sha256) == 64
        int(download.sha256, 16)


def test_install_verifies_checksum_and_writes_executable(tmp_path: Path) -> None:
    ffmpeg_payload = b"fake-ffmpeg"
    ffprobe_payload = b"fake-ffprobe"
    ffmpeg_archive = _archive("ffmpeg", ffmpeg_payload)
    ffprobe_archive = _archive("ffprobe", ffprobe_payload)
    archives = {
        "https://example.test/ffmpeg.zip": ffmpeg_archive,
        "https://example.test/ffprobe.zip": ffprobe_archive,
    }
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(
                url="https://example.test/ffmpeg.zip",
                sha256=hashlib.sha256(ffmpeg_archive).hexdigest(),
            ),
            "ffprobe": binaries.BinaryDownload(
                url="https://example.test/ffprobe.zip",
                sha256=hashlib.sha256(ffprobe_archive).hexdigest(),
            ),
        },
        opener=archives.__getitem__,
    )

    status = manager.install()

    assert (tmp_path / "ffmpeg").read_bytes() == ffmpeg_payload
    assert (tmp_path / "ffprobe").read_bytes() == ffprobe_payload
    assert (tmp_path / "ffmpeg").stat().st_mode & 0o111
    assert status.installed


def test_install_rejects_checksum_mismatch(tmp_path: Path) -> None:
    archive = _archive("ffmpeg", b"fake-ffmpeg")
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(
                url="https://example.test/ffmpeg.zip",
                sha256="0" * 64,
            )
        },
        opener=lambda url: archive,
    )

    with pytest.raises(binaries.BinaryError):
        manager.install()

    assert not (tmp_path / "ffmpeg").exists()


def test_install_reports_missing_archive_member(tmp_path: Path) -> None:
    archive = _archive("ffprobe", b"wrong-member")
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(
                url="https://example.test/ffmpeg.zip",
                sha256=hashlib.sha256(archive).hexdigest(),
            )
        },
        opener=lambda url: archive,
    )

    with pytest.raises(binaries.BinaryError):
        manager.install()


def test_resolve_prefers_override_then_managed_then_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    managed = tmp_path / "ffmpeg"
    managed.write_bytes(b"managed")
    managed.chmod(0o755)

    assert (
        binaries.resolve_executable(
            "ffmpeg", override="/custom/ffmpeg", directory=tmp_path
        )
        == "/custom/ffmpeg"
    )
    assert binaries.resolve_executable("ffmpeg", directory=tmp_path) == str(managed)

    managed.unlink()
    monkeypatch.setattr(binaries.shutil, "which", lambda name: "/usr/local/bin/ffmpeg")
    assert (
        binaries.resolve_executable("ffmpeg", directory=tmp_path)
        == "/usr/local/bin/ffmpeg"
    )

    monkeypatch.setattr(binaries.shutil, "which", lambda name: None)
    assert binaries.resolve_executable("ffmpeg", directory=tmp_path) == "ffmpeg"


def test_resolve_binary_paths_applies_overrides(tmp_path: Path) -> None:
    paths = binaries.resolve_binary_paths(
        ffmpeg_override="/opt/ffmpeg",
        ffprobe_override="/opt/ffprobe",
        directory=tmp_path,
    )

    assert paths.ffmpeg == "/opt/ffmpeg"
    assert paths.ffprobe == "/opt/ffprobe"
