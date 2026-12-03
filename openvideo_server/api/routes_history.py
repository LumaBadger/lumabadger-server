"""HTTP routes for playback progress."""

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from openvideo_server.api.dependencies import AuthContext, AuthDependency
from openvideo_server.core.browser import (
    Browser,
    BrowserError,
    EntryKind,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceUnavailableError,
)
from openvideo_server.storage.db import connect_database
from openvideo_server.storage.repository import (
    clear_playback_history,
    delete_playback_progress,
    list_playback_history,
    upsert_playback_progress,
)


class PlaybackProgressUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position_seconds: float = Field(ge=0, allow_inf_nan=False)
    duration_seconds: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def position_does_not_exceed_duration(self) -> Self:
        if self.position_seconds > self.duration_seconds:
            raise ValueError("position_seconds cannot exceed duration_seconds")
        return self


class PlaybackProgressResponse(BaseModel):
    media_id: str
    position_seconds: float
    duration_seconds: float
    completed: bool
    updated_at: datetime


class HistoryItem(BaseModel):
    media_id: str
    name: str | None
    kind: Literal["video", "audio", "other"]
    available: bool
    position_seconds: float
    duration_seconds: float
    updated_at: datetime


class HistoryListing(BaseModel):
    items: list[HistoryItem]
    total: int = 0
    offset: int = 0
    limit: int = 200
    has_more: bool = False


def create_history_router(
    browser: Browser,
    database_path: str | Path,
    *,
    auth_dependency: AuthDependency,
) -> APIRouter:
    """Create routes for updating playback progress."""
    router = APIRouter()

    @router.put(
        "/api/v1/history/{media_id}",
        response_model=PlaybackProgressResponse,
    )
    async def update_progress(
        media_id: str,
        update: PlaybackProgressUpdate,
        device: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> PlaybackProgressResponse:
        try:
            await asyncio.to_thread(browser.get_media_path, media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        updated_at = int(time.time())
        completed = update.position_seconds >= update.duration_seconds * 0.9
        async with connect_database(database_path) as database:
            await upsert_playback_progress(
                database,
                media_id,
                update.position_seconds,
                update.duration_seconds,
                completed,
                updated_at,
                device_id=device.device_id if device is not None else None,
            )
        return PlaybackProgressResponse(
            media_id=media_id,
            position_seconds=update.position_seconds,
            duration_seconds=update.duration_seconds,
            completed=completed,
            updated_at=datetime.fromtimestamp(updated_at, tz=UTC),
        )

    @router.get("/api/v1/history", response_model=HistoryListing)
    async def list_history(
        device: Annotated[AuthContext | None, Depends(auth_dependency)],
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> HistoryListing:
        async with connect_database(database_path) as database:
            if device is None:
                rows = await list_playback_history(database, global_only=True)
            else:
                rows = await list_playback_history(database, device_id=device.device_id)

        items: list[HistoryItem] = []
        for row in rows:
            try:
                name, kind = await asyncio.to_thread(
                    browser.get_media_name_and_kind,
                    row.media_id,
                )
            except BrowserError:
                display_name = None
                history_kind: Literal["video", "audio", "other"] = "other"
                available = False
            else:
                display_name = name
                history_kind = _history_kind(kind)
                available = True
            items.append(
                HistoryItem(
                    media_id=row.media_id,
                    name=display_name,
                    kind=history_kind,
                    available=available,
                    position_seconds=row.position_seconds,
                    duration_seconds=row.duration_seconds,
                    updated_at=datetime.fromtimestamp(row.updated_at, tz=UTC),
                )
            )
        total = len(items)
        page = items[offset : offset + limit]
        return HistoryListing(
            items=page,
            total=total,
            offset=offset,
            limit=limit,
            has_more=offset + len(page) < total,
        )

    @router.delete(
        "/api/v1/history/{media_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
    )
    async def delete_history_item(
        media_id: str,
        device: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> Response:
        async with connect_database(database_path) as database:
            deleted = await delete_playback_progress(
                database,
                media_id,
                device_id=device.device_id if device is not None else None,
            )
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="History entry not found",
            )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.delete(
        "/api/v1/history",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
    )
    async def clear_history(
        device: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> Response:
        async with connect_database(database_path) as database:
            if device is None:
                await clear_playback_history(database, global_only=True)
            else:
                await clear_playback_history(database, device_id=device.device_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router


def _history_kind(kind: EntryKind) -> Literal["video", "audio", "other"]:
    if kind is EntryKind.VIDEO:
        return "video"
    if kind is EntryKind.AUDIO:
        return "audio"
    return "other"
