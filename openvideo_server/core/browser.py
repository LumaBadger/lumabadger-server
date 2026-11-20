"""On-demand, sandboxed browsing of configured media sources."""

import hashlib
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

from pydantic import BaseModel

from openvideo_server.config import SourceConfig

VIDEO_EXTENSIONS = frozenset(
    {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".ts", ".webm"}
)
AUDIO_EXTENSIONS = frozenset({".aac", ".aiff", ".flac", ".m4a", ".mp3", ".ogg", ".wav"})


class BrowserError(Exception):
    """Base error for browser operations."""


class BrowserSecurityError(BrowserError):
    """Raised when an identifier or path would escape configured sources."""


class InvalidIdentifierError(BrowserSecurityError):
    """Raised when an identifier is unknown or has the wrong kind."""


class PathOutsideSourceError(BrowserSecurityError):
    """Raised when a path resolves outside its configured source."""


class SourceUnavailableError(BrowserError):
    """Raised when a configured source or an entry is unavailable."""


class DirectoryReadError(BrowserError):
    """Raised when a source directory cannot be read."""


class EntryKind(StrEnum):
    DIRECTORY = "directory"
    VIDEO = "video"
    AUDIO = "audio"
    FILE = "file"


class DirectoryEntry(BaseModel):
    id: str
    name: str
    kind: EntryKind
    size_bytes: int | None
    modified_at: int


class DirectoryListing(BaseModel):
    source_id: str
    directory_id: str
    entries: list[DirectoryEntry]


class SourceSummary(BaseModel):
    id: str
    name: str


@dataclass(frozen=True)
class _Source:
    id: str
    name: str
    root: Path


class Browser:
    """Browse configured roots without traversing or indexing entire trees."""

    def __init__(self, sources: list[SourceConfig]) -> None:
        self._sources: dict[str, _Source] = {}
        self._identifiers: dict[str, tuple[str, PurePosixPath, bool]] = {}

        source_ids = [source.id for source in sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("source ids must be unique")

        for source in sources:
            if not source.enabled:
                continue
            configured_source = _Source(
                source.id,
                source.name,
                source.path.resolve(),
            )
            self._sources[source.id] = configured_source
            self._register_identifier(
                configured_source.id,
                PurePosixPath(),
                is_directory=True,
            )

    def list_sources(self) -> list[SourceSummary]:
        """Return enabled source identifiers and display names only."""
        return [
            SourceSummary(id=source.id, name=source.name)
            for source in self._sources.values()
        ]

    def browse_source(self, source_id: str) -> DirectoryListing:
        """List the root of an enabled configured source."""
        source = self._sources.get(source_id)
        if source is None:
            raise SourceUnavailableError("Configured source is unavailable")
        directory_id = self._identifier(source.id, PurePosixPath())
        return self.browse_directory(directory_id)

    def browse_source_path(
        self,
        source_id: str,
        relative_path: str,
    ) -> DirectoryListing:
        """List a source-relative directory addressed by a logical client path."""
        source = self._sources.get(source_id)
        if source is None:
            raise SourceUnavailableError("Configured source is unavailable")

        relative = PurePosixPath(relative_path)
        if relative.is_absolute() or ".." in relative.parts or "\x00" in relative_path:
            raise PathOutsideSourceError("Requested path is outside configured source")

        directory_path = resolve_source_path(source.root, relative)
        try:
            if not directory_path.is_dir():
                raise SourceUnavailableError("Directory is unavailable")
        except OSError as exc:
            raise SourceUnavailableError("Directory is unavailable") from exc

        directory_id = self._register_identifier(
            source.id,
            relative,
            is_directory=True,
        )
        return self.browse_directory(directory_id)

    def browse_directory(self, directory_id: str) -> DirectoryListing:
        """List one previously returned directory identifier."""
        source_id, relative_path, is_directory = self._resolve_identifier(directory_id)
        if not is_directory:
            raise InvalidIdentifierError("Identifier does not refer to a directory")
        source = self._sources[source_id]
        directory_path = resolve_source_path(source.root, relative_path)

        try:
            if not directory_path.is_dir():
                raise SourceUnavailableError("Directory is unavailable")
            entries = self._read_entries(source, relative_path, directory_path)
        except OSError as exc:
            raise DirectoryReadError("Could not read configured directory") from exc

        entries.sort(key=lambda entry: (entry.name.casefold(), entry.name))
        return DirectoryListing(
            source_id=source.id,
            directory_id=directory_id,
            entries=entries,
        )

    def get_media_path(self, media_id: str) -> Path:
        """Resolve a previously returned file identifier for internal media work."""
        source_id, relative_path, is_directory = self._resolve_identifier(media_id)
        if is_directory:
            raise InvalidIdentifierError("Identifier does not refer to a media file")

        source = self._sources[source_id]
        media_path = resolve_source_path(source.root, relative_path)
        try:
            if not media_path.is_file():
                raise SourceUnavailableError("Media file is unavailable")
        except OSError as exc:
            raise SourceUnavailableError("Media file is unavailable") from exc
        return media_path

    def get_media_name_and_kind(self, media_id: str) -> tuple[str, EntryKind]:
        """Return a media file's display name and kind."""
        media_path = self.get_media_path(media_id)
        return media_path.name, _file_kind(media_path.name)

    def _read_entries(
        self,
        source: _Source,
        relative_directory: PurePosixPath,
        directory_path: Path,
    ) -> list[DirectoryEntry]:
        entries: list[DirectoryEntry] = []
        with os.scandir(directory_path) as directory_entries:
            for entry in directory_entries:
                if entry.is_symlink():
                    continue

                relative_path = relative_directory / entry.name
                resolve_source_path(source.root, relative_path)
                if entry.is_dir(follow_symlinks=False):
                    kind = EntryKind.DIRECTORY
                    is_directory = True
                    size_bytes = None
                elif entry.is_file(follow_symlinks=False):
                    kind = _file_kind(entry.name)
                    is_directory = False
                    size_bytes = entry.stat(follow_symlinks=False).st_size
                else:
                    continue

                stat = entry.stat(follow_symlinks=False)
                entries.append(
                    DirectoryEntry(
                        id=self._register_identifier(
                            source.id,
                            relative_path,
                            is_directory=is_directory,
                        ),
                        name=entry.name,
                        kind=kind,
                        size_bytes=size_bytes,
                        modified_at=int(stat.st_mtime),
                    )
                )
        return entries

    def _register_identifier(
        self,
        source_id: str,
        relative_path: PurePosixPath,
        *,
        is_directory: bool,
    ) -> str:
        identifier = _opaque_id(source_id, relative_path)
        value = (source_id, relative_path, is_directory)
        existing = self._identifiers.get(identifier)
        if existing is not None and existing != value:
            raise BrowserError("Identifier collision")
        self._identifiers[identifier] = value
        return identifier

    def _identifier(self, source_id: str, relative_path: PurePosixPath) -> str:
        return _opaque_id(source_id, relative_path)

    def _resolve_identifier(self, identifier: str) -> tuple[str, PurePosixPath, bool]:
        resolved = self._identifiers.get(identifier)
        if resolved is None:
            raise InvalidIdentifierError("Unknown or expired identifier")
        return resolved


def resolve_source_path(
    source_root: str | Path,
    relative_path: str | os.PathLike[str],
) -> Path:
    """Join a relative path to a source only if its real path remains contained."""
    root = Path(source_root).resolve()
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts or "\x00" in str(relative):
        raise PathOutsideSourceError("Requested path is outside configured source")

    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise PathOutsideSourceError("Requested path is outside configured source")
    return target


def _opaque_id(source_id: str, relative_path: PurePosixPath) -> str:
    relative = "" if relative_path == PurePosixPath() else relative_path.as_posix()
    digest = hashlib.sha256(f"{source_id}\0{relative}".encode()).hexdigest()
    return digest


def _file_kind(filename: str) -> EntryKind:
    extension = Path(filename).suffix.lower()
    if extension in VIDEO_EXTENSIONS:
        return EntryKind.VIDEO
    if extension in AUDIO_EXTENSIONS:
        return EntryKind.AUDIO
    return EntryKind.FILE
