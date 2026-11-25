"""Managed ffmpeg binaries and executable resolution."""

import hashlib
import io
import logging
import os
import platform
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from openvideo_server import runtime

logger = logging.getLogger(__name__)

FFMPEG_BINARY = "ffmpeg"
FFPROBE_BINARY = "ffprobe"
BINARY_NAMES = (FFMPEG_BINARY, FFPROBE_BINARY)
DOWNLOAD_TIMEOUT_SECONDS = 120
_USER_AGENT = "openvideo-server/0.1"
_EXECUTABLE_MODE = (
    stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
)


class BinaryError(Exception):
    """Raised when a helper binary cannot be resolved or installed."""


@dataclass(frozen=True)
class BinaryDownload:
    """One pinned binary archive."""

    url: str
    sha256: str


@dataclass(frozen=True)
class BinaryRelease:
    """A pinned set of per-architecture binary downloads."""

    version: str
    downloads: dict[str, dict[str, BinaryDownload]]


@dataclass(frozen=True)
class BinaryPaths:
    """Resolved executables handed to the media pipeline."""

    ffmpeg: str = FFMPEG_BINARY
    ffprobe: str = FFPROBE_BINARY


@dataclass(frozen=True)
class BinaryStatus:
    """Installation state of the managed helper binaries."""

    version: str
    architecture: str
    directory: Path
    ffmpeg_path: Path
    ffprobe_path: Path
    ffmpeg_installed: bool
    ffprobe_installed: bool

    @property
    def installed(self) -> bool:
        return self.ffmpeg_installed and self.ffprobe_installed


FFMPEG_RELEASE = BinaryRelease(
    version="9.1",
    downloads={
        "arm64": {
            FFMPEG_BINARY: BinaryDownload(
                url=(
                    "https://ffmpeg.martin-riedl.de/download/macos/arm64/"
                    "1795207104_9.1/ffmpeg.zip"
                ),
                sha256="1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
            ),
            FFPROBE_BINARY: BinaryDownload(
                url=(
                    "https://ffmpeg.martin-riedl.de/download/macos/arm64/"
                    "1795207104_9.1/ffprobe.zip"
                ),
                sha256="6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd",
            ),
        },
        "amd64": {
            FFMPEG_BINARY: BinaryDownload(
                url=(
                    "https://ffmpeg.martin-riedl.de/download/macos/amd64/"
                    "1795212433_9.1/ffmpeg.zip"
                ),
                sha256="35b3d82cccc2c1d644d49d15f5e57eb913a08ef68f798042c90eecec62c51f1e",
            ),
            FFPROBE_BINARY: BinaryDownload(
                url=(
                    "https://ffmpeg.martin-riedl.de/download/macos/amd64/"
                    "1795212433_9.1/ffprobe.zip"
                ),
                sha256="41ca7b7cba7992e33f1da3f1bf54db8ec103a4d387b1bfac3162062e8b1074ad",
            ),
        },
    },
)


def current_architecture(machine: str | None = None) -> str:
    """Map a platform machine name onto a pinned build architecture."""
    normalized = (machine or platform.machine()).casefold()
    if normalized in {"arm64", "aarch64"}:
        return "arm64"
    if normalized in {"x86_64", "amd64"}:
        return "amd64"
    raise BinaryError(f"Unsupported macOS architecture: {normalized}")


def downloads_for(architecture: str | None = None) -> dict[str, BinaryDownload]:
    """Return the pinned downloads for one architecture."""
    resolved = architecture or current_architecture()
    try:
        return dict(FFMPEG_RELEASE.downloads[resolved])
    except KeyError as exc:
        raise BinaryError(f"No pinned ffmpeg build for {resolved}") from exc


def is_executable_file(path: str | Path) -> bool:
    """Return whether a path is a file that the current user can execute."""
    candidate = Path(path)
    return candidate.is_file() and os.access(candidate, os.X_OK)


def resolve_executable(
    name: str,
    *,
    override: str | None = None,
    directory: str | Path | None = None,
) -> str:
    """Resolve a binary as override, managed copy, PATH entry, then bare name."""
    if override:
        return str(Path(override).expanduser())
    managed = (Path(directory) if directory else runtime.binary_directory()) / name
    if is_executable_file(managed):
        return str(managed)
    discovered = shutil.which(name)
    if discovered:
        return discovered
    return name


def resolve_binary_paths(
    ffmpeg_override: str | None = None,
    ffprobe_override: str | None = None,
    *,
    directory: str | Path | None = None,
) -> BinaryPaths:
    """Resolve both media executables for the application."""
    return BinaryPaths(
        ffmpeg=resolve_executable(
            FFMPEG_BINARY,
            override=ffmpeg_override,
            directory=directory,
        ),
        ffprobe=resolve_executable(
            FFPROBE_BINARY,
            override=ffprobe_override,
            directory=directory,
        ),
    )


class FFmpegManager:
    """Install and report on the pinned ffmpeg and ffprobe builds."""

    def __init__(
        self,
        *,
        directory: str | Path | None = None,
        architecture: str | None = None,
        downloads: dict[str, BinaryDownload] | None = None,
        opener: Callable[[str], bytes] | None = None,
    ) -> None:
        self._directory = (
            Path(directory) if directory is not None else runtime.binary_directory()
        )
        self._architecture = architecture or current_architecture()
        self._downloads = (
            downloads if downloads is not None else downloads_for(self._architecture)
        )
        self._opener = opener or _download_bytes

    def status(self) -> BinaryStatus:
        """Return the current installation state without touching the network."""
        ffmpeg_path = self._directory / FFMPEG_BINARY
        ffprobe_path = self._directory / FFPROBE_BINARY
        return BinaryStatus(
            version=FFMPEG_RELEASE.version,
            architecture=self._architecture,
            directory=self._directory,
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=ffprobe_path,
            ffmpeg_installed=is_executable_file(ffmpeg_path),
            ffprobe_installed=is_executable_file(ffprobe_path),
        )

    def install(self, *, force: bool = False) -> BinaryStatus:
        """Download and verify any missing binaries, then return the status."""
        runtime.ensure_directory(self._directory)
        for name in BINARY_NAMES:
            download = self._downloads.get(name)
            if download is None:
                raise BinaryError(f"No pinned download configured for {name}")
            target = self._directory / name
            if not force and is_executable_file(target):
                logger.info("%s is already installed at %s", name, target)
                continue
            self._install_one(name, download, target)
        return self.status()

    def update(self) -> BinaryStatus:
        """Replace any existing binaries with the pinned builds."""
        return self.install(force=True)

    def _install_one(
        self,
        name: str,
        download: BinaryDownload,
        target: Path,
    ) -> None:
        logger.info("Downloading %s %s", name, FFMPEG_RELEASE.version)
        archive = self._opener(download.url)
        digest = hashlib.sha256(archive).hexdigest()
        if digest != download.sha256:
            raise BinaryError(
                f"Checksum mismatch for {name}: expected {download.sha256}, "
                f"received {digest}"
            )
        _write_executable(_extract_member(archive, name), target)


def _download_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        return response.read()


def _extract_member(archive: bytes, name: str) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            for info in bundle.infolist():
                if not info.is_dir() and Path(info.filename).name == name:
                    return bundle.read(info)
    except zipfile.BadZipFile as exc:
        raise BinaryError(f"Downloaded {name} archive is invalid") from exc
    raise BinaryError(f"Downloaded archive does not contain {name}")


def _write_executable(content: bytes, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}-",
    )
    try:
        with os.fdopen(descriptor, "wb") as temp_file:
            temp_file.write(content)
        os.chmod(temp_name, _EXECUTABLE_MODE)
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
