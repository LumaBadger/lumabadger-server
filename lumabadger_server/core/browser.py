"""On-demand, sandboxed browsing of configured media sources."""

import hashlib
import json
import logging
import os
import threading
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

from pydantic import BaseModel

from lumabadger_server.config import SourceConfig

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = frozenset(
    {
        ".avi",
        ".flv",
        ".m4v",
        ".mkv",
        ".mov",
        ".mp4",
        ".mpeg",
        ".mpg",
        ".ts",
        ".webm",
        ".wmv",
    }
)
AUDIO_EXTENSIONS = frozenset(
    {
        ".aac",
        ".adts",
        ".aif",
        ".aiff",
        ".caf",
        ".flac",
        ".m4a",
        ".mp3",
        ".oga",
        ".ogg",
        ".opus",
        ".wav",
    }
)
IMAGE_EXTENSIONS = frozenset(
    {
        ".avif",
        ".bmp",
        ".gif",
        ".heic",
        ".jpeg",
        ".jpg",
        ".png",
        ".tif",
        ".tiff",
        ".webp",
    }
)
DEFAULT_BROWSE_LIMIT = 200
MAXIMUM_BROWSE_LIMIT = 1000
IDENTIFIER_STORE_VERSION = 1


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


class SourcePermissionError(BrowserError):
    """Raised when the operating system denies access to a source."""

    def __init__(self, path: str | Path) -> None:
        super().__init__("Source access was denied by the operating system")
        self.path = Path(path)


class EntryKind(StrEnum):
    DIRECTORY = "directory"
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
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
    total_entries: int = 0
    offset: int = 0
    limit: int = DEFAULT_BROWSE_LIMIT
    has_more: bool = False


class SourceSummary(BaseModel):
    id: str
    name: str
    read_only: bool = True


@dataclass(frozen=True)
class _Source:
    id: str
    name: str
    root: Path


@dataclass(frozen=True)
class _EntryCandidate:
    name: str
    is_directory: bool


class Browser:
    """Browse configured roots without traversing or indexing entire trees."""

    def __init__(
        self,
        sources: list[SourceConfig],
        identifier_store_path: str | Path | None = None,
    ) -> None:
        self._sources: dict[str, _Source] = {}
        self._identifiers: dict[str, tuple[str, PurePosixPath, bool]] = {}
        self._identifier_store_path = (
            None
            if identifier_store_path is None
            else Path(identifier_store_path).expanduser()
        )
        self._store_lock = threading.Lock()
        self._store_dirty = False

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

        self._load_identifier_store()
        self._persist_identifier_store()
        logger.debug(
            "Browser initialized with %d enabled source(s): %s",
            len(self._sources),
            ", ".join(self._sources),
        )

    def list_sources(self) -> list[SourceSummary]:
        """Return enabled source identifiers and display names only."""
        return [
            SourceSummary(
                id=source.id,
                name=source.name,
                read_only=True,
            )
            for source in self._sources.values()
        ]

    def source_root_id(self, source_id: str) -> str:
        """Return the opaque directory identifier for an enabled source root."""
        if source_id not in self._sources:
            raise SourceUnavailableError("Configured source is unavailable")
        return self._identifier(source_id, PurePosixPath())

    def browse_source(
        self,
        source_id: str,
        *,
        limit: int | None = DEFAULT_BROWSE_LIMIT,
        offset: int = 0,
    ) -> DirectoryListing:
        """List the root of an enabled configured source."""
        source = self._sources.get(source_id)
        if source is None:
            raise SourceUnavailableError("Configured source is unavailable")
        directory_id = self._identifier(source.id, PurePosixPath())
        return self.browse_directory(directory_id, limit=limit, offset=offset)

    def browse_source_path(
        self,
        source_id: str,
        relative_path: str,
        *,
        limit: int | None = DEFAULT_BROWSE_LIMIT,
        offset: int = 0,
    ) -> DirectoryListing:
        """List a source-relative directory addressed by a logical client path."""
        source = self._sources.get(source_id)
        if source is None:
            raise SourceUnavailableError("Configured source is unavailable")

        relative = PurePosixPath(relative_path)
        if relative.is_absolute() or ".." in relative.parts or "\x00" in relative_path:
            raise PathOutsideSourceError("Requested path is outside configured source")

        try:
            directory_path = resolve_source_path(source.root, relative)
        except PermissionError as exc:
            raise SourcePermissionError(source.root) from exc
        try:
            if not directory_path.is_dir():
                raise SourceUnavailableError("Directory is unavailable")
        except PermissionError as exc:
            raise SourcePermissionError(directory_path) from exc
        except OSError as exc:
            raise SourceUnavailableError("Directory is unavailable") from exc

        directory_id = self._register_identifier(
            source.id,
            relative,
            is_directory=True,
        )
        return self.browse_directory(directory_id, limit=limit, offset=offset)

    def browse_directory(
        self,
        directory_id: str,
        *,
        limit: int | None = DEFAULT_BROWSE_LIMIT,
        offset: int = 0,
    ) -> DirectoryListing:
        """List one previously returned directory identifier."""
        if offset < 0:
            raise ValueError("offset cannot be negative")
        if limit is None:
            limit = DEFAULT_BROWSE_LIMIT
        if limit < 1:
            raise ValueError("limit must be positive")
        limit = min(limit, MAXIMUM_BROWSE_LIMIT)

        source_id, relative_path, is_directory = self._resolve_identifier(directory_id)
        if not is_directory:
            raise InvalidIdentifierError("Identifier does not refer to a directory")
        source = self._sources[source_id]
        try:
            directory_path = resolve_source_path(source.root, relative_path)
        except PermissionError as exc:
            raise SourcePermissionError(source.root) from exc

        try:
            if not directory_path.is_dir():
                raise SourceUnavailableError("Directory is unavailable")
            candidates = self._scan_entry_candidates(directory_path)
            total_entries = len(candidates)
            selected = candidates[offset : offset + limit]
            page = [
                self._build_entry(source, relative_path, candidate, directory_path)
                for candidate in selected
            ]
        except PermissionError as exc:
            logger.warning(
                "macOS denied access to directory %s in source %s",
                directory_id,
                source_id,
            )
            raise SourcePermissionError(directory_path) from exc
        except OSError as exc:
            logger.debug(
                "Could not read directory %s in source %s: %s",
                directory_id,
                source_id,
                exc.__class__.__name__,
            )
            raise DirectoryReadError("Could not read configured directory") from exc

        logger.debug(
            "Browsed directory %s in source %s (%d of %d entries)",
            directory_id,
            source_id,
            len(page),
            total_entries,
        )

        self._persist_identifier_store()
        return DirectoryListing(
            source_id=source.id,
            directory_id=directory_id,
            entries=page,
            total_entries=total_entries,
            offset=offset,
            limit=limit,
            has_more=offset + len(page) < total_entries,
        )

    def directory_path(self, directory_id: str) -> str:
        """Return the logical client path for a directory identifier."""
        source_id, relative_path, is_directory = self._resolve_identifier(directory_id)
        if not is_directory:
            raise InvalidIdentifierError("Identifier does not refer to a directory")
        if relative_path == PurePosixPath():
            return f"/{source_id}"
        return f"/{source_id}/{relative_path.as_posix()}"

    def get_media_path(self, media_id: str) -> Path:
        """Resolve a previously returned file identifier for internal media work."""
        source_id, relative_path, is_directory = self._resolve_identifier(media_id)
        if is_directory:
            raise InvalidIdentifierError("Identifier does not refer to a media file")

        source = self._sources[source_id]
        try:
            media_path = resolve_source_path(source.root, relative_path)
        except PermissionError as exc:
            raise SourcePermissionError(source.root) from exc
        try:
            if not media_path.is_file():
                raise SourceUnavailableError("Media file is unavailable")
        except PermissionError as exc:
            logger.warning("macOS denied access to a media file")
            raise SourcePermissionError(media_path) from exc
        except OSError as exc:
            raise SourceUnavailableError("Media file is unavailable") from exc
        return media_path

    def get_media_name_and_kind(self, media_id: str) -> tuple[str, EntryKind]:
        """Return a media file's display name and kind."""
        media_path = self.get_media_path(media_id)
        return media_path.name, _file_kind(media_path.name)

    def _scan_entry_candidates(
        self,
        directory_path: Path,
    ) -> list[_EntryCandidate]:
        candidates: list[_EntryCandidate] = []
        with os.scandir(directory_path) as directory_entries:
            for entry in directory_entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    candidates.append(_EntryCandidate(entry.name, is_directory=True))
                elif entry.is_file(follow_symlinks=False):
                    candidates.append(_EntryCandidate(entry.name, is_directory=False))
        candidates.sort(
            key=lambda candidate: (candidate.name.casefold(), candidate.name)
        )
        return candidates

    def _build_entry(
        self,
        source: _Source,
        relative_directory: PurePosixPath,
        candidate: _EntryCandidate,
        directory_path: Path,
    ) -> DirectoryEntry:
        relative_path = relative_directory / candidate.name
        resolved_path = resolve_source_path(source.root, relative_path)
        stat = resolved_path.stat()
        if candidate.is_directory:
            kind = EntryKind.DIRECTORY
            size_bytes = None
        else:
            kind = _file_kind(candidate.name)
            size_bytes = stat.st_size
        return DirectoryEntry(
            id=self._register_identifier(
                source.id,
                relative_path,
                is_directory=candidate.is_directory,
            ),
            name=candidate.name,
            kind=kind,
            size_bytes=size_bytes,
            modified_at=int(stat.st_mtime),
        )

    def _register_identifier(
        self,
        source_id: str,
        relative_path: PurePosixPath,
        *,
        is_directory: bool,
    ) -> str:
        identifier = _opaque_id(source_id, relative_path)
        value = (source_id, relative_path, is_directory)
        with self._store_lock:
            existing = self._identifiers.get(identifier)
            if existing is not None and existing != value:
                raise BrowserError("Identifier collision")
            if existing is None:
                self._identifiers[identifier] = value
                self._store_dirty = True
        return identifier

    def _identifier(self, source_id: str, relative_path: PurePosixPath) -> str:
        return _opaque_id(source_id, relative_path)

    def _resolve_identifier(self, identifier: str) -> tuple[str, PurePosixPath, bool]:
        with self._store_lock:
            resolved = self._identifiers.get(identifier)
        if resolved is None:
            raise InvalidIdentifierError("Unknown or expired identifier")
        return resolved

    def _load_identifier_store(self) -> None:
        if self._identifier_store_path is None:
            return
        try:
            payload = json.loads(
                self._identifier_store_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        identifiers = payload.get("identifiers")
        if not isinstance(identifiers, dict):
            return

        for identifier, record in identifiers.items():
            if not isinstance(identifier, str) or not isinstance(record, dict):
                continue
            source_id = record.get("source_id")
            relative_path = record.get("path")
            is_directory = record.get("is_directory")
            if (
                not isinstance(source_id, str)
                or not isinstance(relative_path, str)
                or not isinstance(is_directory, bool)
            ):
                continue
            if source_id not in self._sources:
                continue
            relative = PurePosixPath(relative_path)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            if _opaque_id(source_id, relative) != identifier:
                continue
            self._identifiers.setdefault(
                identifier, (source_id, relative, is_directory)
            )

    def _persist_identifier_store(self) -> None:
        if self._identifier_store_path is None:
            return
        with self._store_lock:
            if not self._store_dirty:
                return
            payload = {
                "version": IDENTIFIER_STORE_VERSION,
                "identifiers": {
                    identifier: {
                        "source_id": source_id,
                        "path": ""
                        if relative_path == PurePosixPath()
                        else relative_path.as_posix(),
                        "is_directory": is_directory,
                    }
                    for identifier, (
                        source_id,
                        relative_path,
                        is_directory,
                    ) in self._identifiers.items()
                },
            }
            try:
                self._identifier_store_path.parent.mkdir(parents=True, exist_ok=True)
                temporary_path = self._identifier_store_path.with_name(
                    f".{self._identifier_store_path.name}.tmp"
                )
                temporary_path.write_text(
                    json.dumps(payload, separators=(",", ":")),
                    encoding="utf-8",
                )
                os.replace(temporary_path, self._identifier_store_path)
            except OSError:
                return
            self._store_dirty = False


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
    if extension in IMAGE_EXTENSIONS:
        return EntryKind.IMAGE
    return EntryKind.FILE
