"""Managed ffmpeg binaries and executable resolution."""

import asyncio
import hashlib
import io
import logging
import os
import platform
import re
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lumabadger_server import runtime

logger = logging.getLogger(__name__)

FFMPEG_BINARY = "ffmpeg"
FFPROBE_BINARY = "ffprobe"
BINARY_NAMES = (FFMPEG_BINARY, FFPROBE_BINARY)
DOWNLOAD_TIMEOUT_SECONDS = 120
MACOS_SYSTEM = "darwin"
_APPLE_SILICON_MACHINES = {"arm64", "aarch64"}
_INTEL_MACHINES = {"x86_64", "amd64"}
_USER_AGENT = "lumabadger-server/0.1"
_VERSION_PATTERN = re.compile(r"\bversion\s+(\d+(?:\.\d+)*)")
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


class ManagedBinaryManager(Protocol):
    """The managed binary operations a refresh needs."""

    def status(self) -> BinaryStatus: ...

    def update(self) -> BinaryStatus: ...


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
    },
)


def host_architecture(machine: str | None = None) -> str:
    """Return the normalized machine name of this host."""
    return (machine or platform.machine()).casefold()


def is_macos(system: str | None = None) -> bool:
    """Return whether this host runs macOS."""
    resolved = system if system is not None else platform.system()
    return resolved.casefold() == MACOS_SYSTEM


def managed_build_architecture(
    machine: str | None = None,
    system: str | None = None,
) -> str | None:
    """Return the managed build architecture for this platform, if there is one.

    The pinned downloads are macOS builds for Apple Silicon, so every other
    platform has to supply its own ffmpeg.
    """
    if not is_macos(system):
        return None
    if host_architecture(machine) in _APPLE_SILICON_MACHINES:
        return "arm64"
    return None


def unsupported_platform_message(
    machine: str | None = None,
    system: str | None = None,
) -> str:
    """Explain why this platform has no managed ffmpeg build."""
    normalized = host_architecture(machine)
    system_name = (system if system is not None else platform.system()).casefold()
    if system_name == MACOS_SYSTEM and normalized in _INTEL_MACHINES:
        return "Intel Macs are not supported; LumaBadger Server requires Apple Silicon."
    if normalized not in _APPLE_SILICON_MACHINES | _INTEL_MACHINES:
        return f"Unsupported architecture: {normalized}"
    return (
        f"No managed ffmpeg build is available for {normalized} on {system_name}. "
        "Install ffmpeg and ffprobe on PATH, or set binaries.ffmpeg and "
        "binaries.ffprobe in the configuration."
    )


def current_architecture(machine: str | None = None, system: str | None = None) -> str:
    """Map this platform onto a supported managed build architecture."""
    architecture = managed_build_architecture(machine, system)
    if architecture is None:
        raise BinaryError(unsupported_platform_message(machine, system))
    return architecture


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


def executable_available(executable: str) -> bool:
    """Return whether a resolved executable path or bare name can be run."""
    path = Path(executable).expanduser()
    if path.is_absolute() or "/" in executable:
        return path.is_file()
    return shutil.which(executable) is not None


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
        self._architecture = architecture
        self._downloads = downloads
        self._opener = opener or _download_bytes
        self._resolved_architecture: str | None = None

    @property
    def architecture(self) -> str:
        """Return the architecture the managed binaries use for this platform."""
        if self._resolved_architecture is None:
            managed = managed_build_architecture()
            self._resolved_architecture = (
                managed if managed is not None else host_architecture()
            )
        return self._resolved_architecture

    def _pinned_downloads(self) -> dict[str, BinaryDownload]:
        """Return the pinned downloads, or explain why there are none."""
        if self._downloads is not None:
            return self._downloads
        if self._architecture is None:
            managed = managed_build_architecture()
            if managed is None:
                raise BinaryError(unsupported_platform_message())
            return downloads_for(managed)
        return downloads_for(self._architecture)

    def status(self) -> BinaryStatus:
        """Return the current installation state without touching the network."""
        ffmpeg_path = self._directory / FFMPEG_BINARY
        ffprobe_path = self._directory / FFPROBE_BINARY
        return BinaryStatus(
            version=FFMPEG_RELEASE.version,
            architecture=self.architecture,
            directory=self._directory,
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=ffprobe_path,
            ffmpeg_installed=is_executable_file(ffmpeg_path),
            ffprobe_installed=is_executable_file(ffprobe_path),
        )

    def install(self, *, force: bool = False) -> BinaryStatus:
        """Download and verify any missing binaries, then return the status."""
        downloads = self._pinned_downloads()
        runtime.ensure_directory(self._directory)
        for name in BINARY_NAMES:
            download = downloads.get(name)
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
        logger.info(
            "Downloading %s %s from %s", name, FFMPEG_RELEASE.version, download.url
        )
        try:
            archive = self._opener(download.url)
        except BinaryError:
            raise
        except Exception as exc:
            raise BinaryError(
                f"Could not download {name} from {download.url} "
                f"({exc.__class__.__name__}: {exc}). "
                f"{path_fallback_summary(name)}. "
                f"Set binaries.{name} in the configuration to use a different binary."
            ) from exc
        digest = hashlib.sha256(archive).hexdigest()
        if digest != download.sha256:
            raise BinaryError(
                f"Checksum mismatch for {name} downloaded from {download.url}: "
                f"expected {download.sha256}, received {digest}. "
                f"{path_fallback_summary(name)}. "
                f"Set binaries.{name} in the configuration to use a different binary."
            )
        try:
            content = _extract_member(archive, name)
        except BinaryError as exc:
            raise BinaryError(
                f"{exc} (downloaded from {download.url}). "
                f"{path_fallback_summary(name)}. "
                f"Set binaries.{name} in the configuration to use a different binary."
            ) from exc
        _write_executable(content, target)


def path_fallback_summary(name: str) -> str:
    """Describe whether a usable binary is available on PATH."""
    discovered = shutil.which(name)
    if discovered is None:
        return f"No {name} was found on PATH"
    return f"A {name} is available on PATH at {discovered}"


def parse_binary_version(output: str) -> str | None:
    """Return the version number reported by `ffmpeg -version` output."""
    for line in output.splitlines():
        match = _VERSION_PATTERN.search(line)
        if match is not None:
            return match.group(1)
    return None


def version_key(version: str) -> tuple[int, ...]:
    """Return a comparable tuple for a dotted version string."""
    numbers: list[int] = []
    for component in version.split("."):
        leading = re.match(r"\d+", component.strip())
        if leading is None:
            break
        numbers.append(int(leading.group(0)))
    return tuple(numbers)


def is_older_version(installed: str, pinned: str) -> bool:
    """Return whether the installed version predates the pinned version."""
    installed_key = version_key(installed)
    pinned_key = version_key(pinned)
    if not installed_key or not pinned_key:
        return False
    length = len(pinned_key)
    comparable = installed_key[:length] + (0,) * max(0, length - len(installed_key))
    return comparable < pinned_key


async def detect_binary_version(executable: str) -> str | None:
    """Return the version an installed binary reports, or None when unknown."""
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            "-version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        return None
    stdout, _ = await process.communicate()
    if process.returncode != 0:
        return None
    return parse_binary_version(stdout.decode("utf-8", "replace"))


@dataclass(frozen=True)
class BinaryRefresh:
    """Outcome of comparing the managed binaries with the pinned release."""

    updated: bool
    installed_version: str | None
    pinned_version: str
    detail: str


async def refresh_managed_binaries(
    *,
    ffmpeg_override: str | None = None,
    ffprobe_override: str | None = None,
    resolved_ffmpeg: str | None = None,
    directory: str | Path | None = None,
    manager: ManagedBinaryManager | None = None,
) -> BinaryRefresh:
    """Update the managed binaries when the installed build predates the pin.

    Custom binary paths are never replaced, and only the managed copies in the
    binary directory are ever touched.
    """
    pinned_version = FFMPEG_RELEASE.version
    if ffmpeg_override or ffprobe_override:
        return BinaryRefresh(
            False,
            None,
            pinned_version,
            "custom binary paths are configured",
        )
    resolved_manager = (
        manager if manager is not None else FFmpegManager(directory=directory)
    )
    if manager is None and managed_build_architecture() is None:
        return BinaryRefresh(
            False,
            None,
            pinned_version,
            "managed binaries are not available on this platform",
        )
    status = resolved_manager.status()
    if resolved_ffmpeg is not None and not _same_path(
        Path(resolved_ffmpeg),
        status.ffmpeg_path,
    ):
        return BinaryRefresh(
            False,
            None,
            pinned_version,
            "the server is not using the managed ffmpeg",
        )
    if not status.installed:
        return BinaryRefresh(
            False,
            None,
            pinned_version,
            "the managed binaries are not installed",
        )
    installed_version = await detect_binary_version(str(status.ffmpeg_path))
    if installed_version is None:
        return BinaryRefresh(
            False,
            None,
            pinned_version,
            "the installed ffmpeg version could not be read",
        )
    if not is_older_version(installed_version, pinned_version):
        return BinaryRefresh(
            False,
            installed_version,
            pinned_version,
            f"ffmpeg {installed_version} matches the pinned {pinned_version}",
        )
    logger.info(
        "Updating the managed ffmpeg from %s to %s", installed_version, pinned_version
    )
    await asyncio.to_thread(resolved_manager.update)
    return BinaryRefresh(
        True,
        installed_version,
        pinned_version,
        f"updated the managed ffmpeg from {installed_version} to {pinned_version}",
    )


def _same_path(left: Path, right: Path) -> bool:
    """Return whether two paths point at the same location."""
    try:
        return left.expanduser().resolve() == right.expanduser().resolve()
    except OSError:
        return False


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
