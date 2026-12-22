"""Tests for managed helper binary resolution and installation."""

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from lumabadger_server.media import binaries


def _archive(name: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(name, content)
    return buffer.getvalue()


def test_current_architecture_maps_machine_names() -> None:
    assert binaries.current_architecture("arm64", system="darwin") == "arm64"
    assert binaries.current_architecture("aarch64", system="darwin") == "arm64"

    for machine in ("x86_64", "amd64"):
        with pytest.raises(binaries.BinaryError, match="Apple Silicon"):
            binaries.current_architecture(machine, system="darwin")

    with pytest.raises(binaries.BinaryError, match="Unsupported architecture"):
        binaries.current_architecture("ppc", system="darwin")


def test_current_architecture_explains_other_platforms() -> None:
    with pytest.raises(binaries.BinaryError) as failure:
        binaries.current_architecture("x86_64", system="Linux")

    message = str(failure.value)
    assert "Apple Silicon" not in message
    assert "No managed ffmpeg build is available for x86_64 on linux" in message
    assert "PATH" in message


def test_managed_build_architecture_is_macos_only() -> None:
    assert binaries.managed_build_architecture("arm64", system="darwin") == "arm64"
    assert binaries.managed_build_architecture("arm64", system="linux") is None
    assert binaries.managed_build_architecture("x86_64", system="darwin") is None


def test_status_and_install_on_a_platform_without_a_managed_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    manager = binaries.FFmpegManager(directory=tmp_path)
    status = manager.status()

    assert status.architecture == "x86_64"
    assert status.installed is False

    with pytest.raises(binaries.BinaryError, match="No managed ffmpeg build"):
        manager.install()


async def test_refresh_reports_a_platform_without_a_managed_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    result = await binaries.refresh_managed_binaries(directory=tmp_path)

    assert result.updated is False
    assert "not available on this platform" in result.detail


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


def test_install_reports_the_attempted_url_when_the_download_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://example.test/ffmpeg.zip"
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(url=url, sha256="0" * 64),
        },
        opener=_raise_download_error,
    )
    monkeypatch.setattr(binaries.shutil, "which", lambda name: "/usr/local/bin/ffmpeg")

    with pytest.raises(binaries.BinaryError) as failure:
        manager.install()

    message = str(failure.value)
    assert url in message
    assert "/usr/local/bin/ffmpeg" in message
    assert "binaries.ffmpeg" in message


def test_install_reports_when_no_binary_is_available_on_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://example.test/ffmpeg.zip"
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(url=url, sha256="0" * 64),
        },
        opener=_raise_download_error,
    )
    monkeypatch.setattr(binaries.shutil, "which", lambda name: None)

    with pytest.raises(binaries.BinaryError) as failure:
        manager.install()

    message = str(failure.value)
    assert url in message
    assert "No ffmpeg was found on PATH" in message
    assert "binaries.ffmpeg" in message


def test_install_reports_the_attempted_url_on_a_checksum_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive("ffmpeg", b"fake-ffmpeg")
    url = "https://example.test/ffmpeg.zip"
    manager = binaries.FFmpegManager(
        directory=tmp_path,
        architecture="arm64",
        downloads={
            "ffmpeg": binaries.BinaryDownload(url=url, sha256="0" * 64),
        },
        opener=lambda requested: archive,
    )
    monkeypatch.setattr(binaries.shutil, "which", lambda name: None)

    with pytest.raises(binaries.BinaryError) as failure:
        manager.install()

    assert url in str(failure.value)
    assert "binaries.ffmpeg" in str(failure.value)


def _raise_download_error(url: str) -> bytes:
    raise OSError("The archive is no longer available")


def test_parse_binary_version_reads_the_reported_build() -> None:
    output = (
        "ffmpeg version 9.1-https://www.martin-riedl.de Copyright (c) 2000-2026\n"
        "built with Apple clang version 14.0.0\n"
    )

    assert binaries.parse_binary_version(output) == "9.1"
    assert binaries.parse_binary_version("no version here") is None


def test_is_older_version_compares_against_the_pinned_version() -> None:
    assert binaries.is_older_version("9.0", "9.1")
    assert binaries.is_older_version("8.9.9", "9.1")
    assert not binaries.is_older_version("9.1", "9.1")
    assert not binaries.is_older_version("9.1.1", "9.1")
    assert not binaries.is_older_version("9.2", "9.1")
    assert not binaries.is_older_version("unknown", "9.1")


@pytest.mark.asyncio
async def test_detect_binary_version_reads_the_installed_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeProcess:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"ffmpeg version 9.0\n", b""

    async def fake_create(*args: object, **kwargs: object) -> FakeProcess:
        return FakeProcess()

    monkeypatch.setattr(binaries.asyncio, "create_subprocess_exec", fake_create)

    assert await binaries.detect_binary_version("/bin/ffmpeg") == "9.0"


@pytest.mark.asyncio
async def test_detect_binary_version_reports_a_missing_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create(*args: object, **kwargs: object) -> object:
        raise OSError("No such file or directory")

    monkeypatch.setattr(binaries.asyncio, "create_subprocess_exec", fake_create)

    assert await binaries.detect_binary_version("/bin/ffmpeg") is None


class FakeManager:
    """A stand-in for the managed binary manager."""

    def __init__(self, status: binaries.BinaryStatus) -> None:
        self._status = status
        self.updates = 0

    def status(self) -> binaries.BinaryStatus:
        return self._status

    def update(self) -> binaries.BinaryStatus:
        self.updates += 1
        return self._status


def _status(tmp_path: Path, *, installed: bool = True) -> binaries.BinaryStatus:
    return binaries.BinaryStatus(
        version="9.1",
        architecture="arm64",
        directory=tmp_path,
        ffmpeg_path=tmp_path / "ffmpeg",
        ffprobe_path=tmp_path / "ffprobe",
        ffmpeg_installed=installed,
        ffprobe_installed=installed,
    )


@pytest.mark.asyncio
async def test_refresh_updates_a_managed_binary_that_predates_the_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FakeManager(_status(tmp_path))

    async def fake_detect(executable: str) -> str:
        return "9.0"

    monkeypatch.setattr(binaries, "detect_binary_version", fake_detect)

    result = await binaries.refresh_managed_binaries(manager=manager)

    assert result.updated is True
    assert result.installed_version == "9.0"
    assert result.pinned_version == binaries.FFMPEG_RELEASE.version
    assert manager.updates == 1


@pytest.mark.asyncio
async def test_refresh_leaves_a_current_managed_binary_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = FakeManager(_status(tmp_path))

    async def fake_detect(executable: str) -> str:
        return "9.1"

    monkeypatch.setattr(binaries, "detect_binary_version", fake_detect)

    result = await binaries.refresh_managed_binaries(manager=manager)

    assert result.updated is False
    assert manager.updates == 0


@pytest.mark.asyncio
async def test_refresh_never_replaces_a_configured_binary_path(
    tmp_path: Path,
) -> None:
    manager = FakeManager(_status(tmp_path))

    result = await binaries.refresh_managed_binaries(
        ffmpeg_override="/opt/homebrew/bin/ffmpeg",
        manager=manager,
    )

    assert result.updated is False
    assert "custom binary paths" in result.detail
    assert manager.updates == 0


@pytest.mark.asyncio
async def test_refresh_ignores_binaries_the_server_is_not_using(
    tmp_path: Path,
) -> None:
    manager = FakeManager(_status(tmp_path))

    result = await binaries.refresh_managed_binaries(
        resolved_ffmpeg="/opt/homebrew/bin/ffmpeg",
        manager=manager,
    )

    assert result.updated is False
    assert "not using the managed ffmpeg" in result.detail
    assert manager.updates == 0


@pytest.mark.asyncio
async def test_refresh_ignores_missing_binaries(tmp_path: Path) -> None:
    manager = FakeManager(_status(tmp_path, installed=False))

    result = await binaries.refresh_managed_binaries(manager=manager)

    assert result.updated is False
    assert "not installed" in result.detail
    assert manager.updates == 0
