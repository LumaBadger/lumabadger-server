"""HTTP routes for configured media sources."""

from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from lumabadger_server.api.dependencies import AuthDependency
from lumabadger_server.api.privacy import permission_denied_error
from lumabadger_server.core.browser import (
    DEFAULT_BROWSE_LIMIT,
    MAXIMUM_BROWSE_LIMIT,
    Browser,
    DirectoryListing,
    DirectoryReadError,
    EntryKind,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourcePermissionError,
    SourceSummary,
    SourceUnavailableError,
)


class BrowseItem(BaseModel):
    id: str
    name: str
    path: str
    kind: Literal["folder", "video", "audio", "image", "other"]
    size_bytes: int | None = None
    modified_at: datetime | None = None


class BrowseListing(BaseModel):
    path: str
    parent_path: str | None
    source_id: str | None = None
    directory_id: str | None = None
    items: list[BrowseItem]
    total: int = 0
    offset: int = 0
    limit: int = DEFAULT_BROWSE_LIMIT
    has_more: bool = False


def create_sources_router(
    browser: Browser,
    *,
    auth_dependency: AuthDependency,
) -> APIRouter:
    """Create routes for listing configured sources."""
    router = APIRouter(dependencies=[Depends(auth_dependency)])

    @router.get("/api/v1/sources", response_model=list[SourceSummary])
    def list_sources() -> list[SourceSummary]:
        return browser.list_sources()

    @router.get(
        "/api/v1/sources/{source_id}/browse",
        response_model=BrowseListing,
    )
    def browse_source(
        source_id: str,
        limit: int = Query(default=DEFAULT_BROWSE_LIMIT, ge=1, le=MAXIMUM_BROWSE_LIMIT),
        offset: int = Query(default=0, ge=0),
    ) -> BrowseListing:
        try:
            listing = browser.browse_source(source_id, limit=limit, offset=offset)
        except SourceUnavailableError as exc:
            raise HTTPException(status_code=404, detail="Source not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc
        except (DirectoryReadError, PathOutsideSourceError) as exc:
            raise HTTPException(
                status_code=403,
                detail="Could not read configured source",
            ) from exc
        return _browse_listing_from_directory(
            listing,
            path=f"/{source_id}",
            limit=limit,
        )

    @router.get("/api/v1/browse", response_model=BrowseListing)
    def browse_path(
        path: str = Query(default="/"),
        limit: int = Query(default=DEFAULT_BROWSE_LIMIT, ge=1, le=MAXIMUM_BROWSE_LIMIT),
        offset: int = Query(default=0, ge=0),
    ) -> BrowseListing:
        try:
            return _browse_path(browser, path, limit=limit, offset=offset)
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Directory not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Requested path is outside configured source",
            ) from exc
        except DirectoryReadError as exc:
            raise HTTPException(
                status_code=403,
                detail="Could not read configured directory",
            ) from exc

    @router.get("/api/v1/browse/{directory_id}", response_model=BrowseListing)
    def browse_directory(
        directory_id: str,
        limit: int = Query(default=DEFAULT_BROWSE_LIMIT, ge=1, le=MAXIMUM_BROWSE_LIMIT),
        offset: int = Query(default=0, ge=0),
    ) -> BrowseListing:
        try:
            listing = browser.browse_directory(directory_id, limit=limit, offset=offset)
            path = browser.directory_path(directory_id)
        except InvalidIdentifierError as exc:
            raise HTTPException(status_code=404, detail="Directory not found") from exc
        except SourceUnavailableError as exc:
            raise HTTPException(status_code=404, detail="Directory not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc
        except (DirectoryReadError, PathOutsideSourceError) as exc:
            raise HTTPException(
                status_code=403,
                detail="Could not read configured directory",
            ) from exc
        return _browse_listing_from_directory(listing, path=path, limit=limit)

    return router


def _browse_path(
    browser: Browser,
    path: str,
    *,
    limit: int = DEFAULT_BROWSE_LIMIT,
    offset: int = 0,
) -> BrowseListing:
    normalized = _normalize_path(path)
    sources = browser.list_sources()

    if normalized == "/":
        items = [
            BrowseItem(
                id=browser.source_root_id(source.id),
                name=source.name,
                path=f"/{source.id}",
                kind="folder",
            )
            for source in sources
        ]
        page = items[offset : offset + limit]
        return BrowseListing(
            path="/",
            parent_path=None,
            source_id=None,
            directory_id=None,
            items=page,
            total=len(items),
            offset=offset,
            limit=limit,
            has_more=offset + len(page) < len(items),
        )

    source, relative_path = _source_for_path(normalized, sources)
    listing = browser.browse_source_path(
        source.id,
        relative_path,
        limit=limit,
        offset=offset,
    )
    return _browse_listing_from_directory(listing, path=normalized, limit=limit)


def _browse_listing_from_directory(
    listing: DirectoryListing,
    *,
    path: str,
    limit: int,
) -> BrowseListing:
    return BrowseListing(
        path=path,
        parent_path=_parent_path(path),
        source_id=listing.source_id,
        directory_id=listing.directory_id,
        items=[
            BrowseItem(
                id=entry.id,
                name=entry.name,
                path=_join_path(path, entry.name),
                kind=_app_kind(entry.kind),
                size_bytes=entry.size_bytes,
                modified_at=datetime.fromtimestamp(entry.modified_at, tz=UTC),
            )
            for entry in listing.entries
        ],
        total=listing.total_entries,
        offset=listing.offset,
        limit=limit,
        has_more=listing.has_more,
    )


def _normalize_path(path: str) -> str:
    candidate = path
    if not candidate:
        return "/"
    if not candidate.startswith("/"):
        candidate = f"/{candidate}"
    if "\x00" in candidate:
        raise PathOutsideSourceError("Requested path is outside configured source")

    pure_path = PurePosixPath(candidate)
    if ".." in pure_path.parts:
        raise PathOutsideSourceError("Requested path is outside configured source")

    parts = [part for part in pure_path.parts if part not in ("/", "", ".")]
    return f"/{'/'.join(parts)}" if parts else "/"


def _source_for_path(
    path: str, sources: list[SourceSummary]
) -> tuple[SourceSummary, str]:
    for source in sorted(sources, key=lambda item: len(item.id), reverse=True):
        prefix = f"/{source.id}"
        if path == prefix or path.startswith(f"{prefix}/"):
            return source, path[len(prefix) :].lstrip("/")
    raise InvalidIdentifierError("Unknown source")


def _parent_path(path: str) -> str | None:
    if path == "/":
        return None
    parent = str(PurePosixPath(path).parent)
    return "/" if parent == "." else parent


def _join_path(directory_path: str, name: str) -> str:
    if directory_path == "/":
        return f"/{name}"
    return f"{directory_path.rstrip('/')}/{name}"


def _app_kind(
    kind: EntryKind,
) -> Literal["folder", "video", "audio", "image", "other"]:
    if kind is EntryKind.DIRECTORY:
        return "folder"
    if kind is EntryKind.VIDEO:
        return "video"
    if kind is EntryKind.AUDIO:
        return "audio"
    if kind is EntryKind.IMAGE:
        return "image"
    return "other"
