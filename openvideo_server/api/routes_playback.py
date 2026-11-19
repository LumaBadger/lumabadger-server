"""HTTP routes for HLS playback sessions."""

import mimetypes

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from openvideo_server.core.browser import (
    VIDEO_EXTENSIONS,
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceUnavailableError,
)
from openvideo_server.core.session_manager import (
    HlsSessionManager,
    SessionNotFoundError,
    SessionNotReadyError,
    TranscodeError,
)


class PlaybackSessionRequest(BaseModel):
    media_id: str


class PlaybackSessionResponse(BaseModel):
    session_id: str
    playlist_url: str
    video_encoder: str


def create_playback_router(
    browser: Browser,
    session_manager: HlsSessionManager,
    *,
    require_pairing: bool,
) -> APIRouter:
    """Create routes for starting and serving isolated HLS sessions."""
    router = APIRouter()

    def require_access() -> None:
        if require_pairing:
            raise HTTPException(status_code=403, detail="Pairing is required")

    @router.post(
        "/api/v1/playback/session",
        response_model=PlaybackSessionResponse,
        status_code=201,
    )
    async def create_session(
        request: PlaybackSessionRequest,
    ) -> PlaybackSessionResponse:
        require_access()
        try:
            media_path = browser.get_media_path(request.media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        if media_path.suffix.lower() not in VIDEO_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="HLS transcoding is only available for video files",
            )
        try:
            session = await session_manager.start_session(media_path)
        except TranscodeError as exc:
            raise HTTPException(
                status_code=503,
                detail="Could not start HLS transcoding",
            ) from exc
        return PlaybackSessionResponse(
            session_id=session.id,
            playlist_url=f"/api/v1/playback/{session.id}/master.m3u8",
            video_encoder=session.video_encoder,
        )

    @router.get(
        "/api/v1/playback/{session_id}/master.m3u8",
        response_class=Response,
    )
    def get_playlist(session_id: str) -> Response:
        require_access()
        try:
            playlist = session_manager.get_playlist(session_id)
        except SessionNotReadyError as exc:
            raise HTTPException(
                status_code=503,
                detail="HLS playlist is not ready",
                headers={"Retry-After": "1"},
            ) from exc
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail="Playback session not found"
            ) from exc
        except TranscodeError as exc:
            raise HTTPException(
                status_code=502, detail="HLS transcoding failed"
            ) from exc
        return Response(
            content=playlist,
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-cache"},
        )

    @router.get(
        "/api/v1/playback/{session_id}/{segment_name}",
        response_class=FileResponse,
    )
    def get_segment(session_id: str, segment_name: str) -> FileResponse:
        require_access()
        try:
            segment_path = session_manager.get_segment_path(session_id, segment_name)
        except SessionNotReadyError as exc:
            raise HTTPException(
                status_code=503,
                detail="HLS segment is not ready",
                headers={"Retry-After": "1"},
            ) from exc
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail="HLS segment not found"
            ) from exc
        except TranscodeError as exc:
            raise HTTPException(
                status_code=502, detail="HLS transcoding failed"
            ) from exc
        return FileResponse(
            segment_path,
            media_type=mimetypes.guess_type(segment_path.name)[0] or "video/mp2t",
        )

    @router.delete(
        "/api/v1/playback/{session_id}",
        status_code=204,
        response_class=Response,
    )
    async def delete_session(session_id: str) -> Response:
        require_access()
        try:
            await session_manager.close_session(session_id)
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail="Playback session not found"
            ) from exc
        return Response(status_code=204)

    return router
