"""HTTP routes for configured media sources."""

from fastapi import APIRouter, HTTPException

from openvideo_server.core.browser import (
    Browser,
    DirectoryListing,
    DirectoryReadError,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceSummary,
    SourceUnavailableError,
)


def create_sources_router(
    browser: Browser,
    *,
    require_pairing: bool,
) -> APIRouter:
    """Create routes for listing configured sources."""
    router = APIRouter()

    def require_access() -> None:
        if require_pairing:
            raise HTTPException(status_code=403, detail="Pairing is required")

    @router.get("/api/v1/sources", response_model=list[SourceSummary])
    def list_sources() -> list[SourceSummary]:
        require_access()
        return browser.list_sources()

    @router.get(
        "/api/v1/sources/{source_id}/browse",
        response_model=DirectoryListing,
    )
    def browse_source(source_id: str) -> DirectoryListing:
        require_access()
        try:
            return browser.browse_source(source_id)
        except SourceUnavailableError as exc:
            raise HTTPException(status_code=404, detail="Source not found") from exc
        except (DirectoryReadError, PathOutsideSourceError) as exc:
            raise HTTPException(
                status_code=403,
                detail="Could not read configured source",
            ) from exc

    @router.get("/api/v1/browse/{directory_id}", response_model=DirectoryListing)
    def browse_directory(directory_id: str) -> DirectoryListing:
        require_access()
        try:
            return browser.browse_directory(directory_id)
        except InvalidIdentifierError as exc:
            raise HTTPException(status_code=404, detail="Directory not found") from exc
        except SourceUnavailableError as exc:
            raise HTTPException(status_code=404, detail="Directory not found") from exc
        except (DirectoryReadError, PathOutsideSourceError) as exc:
            raise HTTPException(
                status_code=403,
                detail="Could not read configured directory",
            ) from exc

    return router
