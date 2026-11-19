"""HTTP routes for configured media sources."""

from fastapi import APIRouter, HTTPException

from openvideo_server.core.browser import Browser, SourceSummary


def create_sources_router(
    browser: Browser,
    *,
    require_pairing: bool,
) -> APIRouter:
    """Create routes for listing configured sources."""
    router = APIRouter()

    @router.get("/api/v1/sources", response_model=list[SourceSummary])
    def list_sources() -> list[SourceSummary]:
        if require_pairing:
            raise HTTPException(status_code=403, detail="Pairing is required")
        return browser.list_sources()

    return router
