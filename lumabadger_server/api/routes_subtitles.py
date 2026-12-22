"""HTTP routes for extracting WebVTT subtitle tracks."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as PathParameter
from fastapi.responses import FileResponse

from lumabadger_server.api.dependencies import AuthDependency
from lumabadger_server.core.browser import (
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceUnavailableError,
)
from lumabadger_server.media.probe import ProbeError, probe_media
from lumabadger_server.media.subtitles import (
    SubtitleError,
    SubtitleFfmpegUnavailableError,
    convert_sidecar_subtitle_to_webvtt,
    convert_subtitle_to_webvtt,
    discover_sidecar_subtitles,
)


def create_subtitle_router(
    browser: Browser,
    *,
    auth_dependency: AuthDependency,
    cache_directory: str | Path | None = None,
    ffmpeg_executable: str = "ffmpeg",
    ffprobe_executable: str = "ffprobe",
) -> APIRouter:
    """Create routes that return embedded subtitle tracks as WebVTT."""
    router = APIRouter(dependencies=[Depends(auth_dependency)])

    @router.get(
        "/api/v1/subtitles/{media_id}/sidecar/{track_index}.vtt",
        response_class=FileResponse,
        responses={
            200: {
                "description": "WebVTT subtitle",
                "content": {"text/vtt": {"schema": {"type": "string"}}},
            }
        },
    )
    async def get_sidecar_subtitle(
        media_id: str,
        track_index: int = PathParameter(ge=0),
    ) -> FileResponse:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        sidecars = discover_sidecar_subtitles(media_path)
        if track_index >= len(sidecars):
            raise HTTPException(status_code=404, detail="Subtitle track not found")
        sidecar = sidecars[track_index]

        try:
            subtitle_path = await convert_sidecar_subtitle_to_webvtt(
                media_id,
                sidecar.path,
                sidecar.index,
                cache_directory=cache_directory,
                ffmpeg_executable=ffmpeg_executable,
            )
        except SubtitleFfmpegUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Subtitle conversion is unavailable",
            ) from exc
        except SubtitleError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not convert subtitle to WebVTT",
            ) from exc
        return FileResponse(subtitle_path, media_type="text/vtt")

    @router.get(
        "/api/v1/subtitles/{media_id}/{track_id}.vtt",
        response_class=FileResponse,
        responses={
            200: {
                "description": "WebVTT subtitle",
                "content": {"text/vtt": {"schema": {"type": "string"}}},
            }
        },
    )
    async def get_subtitle(
        media_id: str,
        track_id: int = PathParameter(ge=0),
    ) -> FileResponse:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        try:
            probe_result = await probe_media(
                media_path, ffprobe_executable=ffprobe_executable
            )
        except ProbeError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not inspect media subtitles",
            ) from exc

        subtitle_stream = next(
            (
                stream
                for stream in probe_result.streams
                if stream.index == track_id and stream.codec_type == "subtitle"
            ),
            None,
        )
        if subtitle_stream is None:
            raise HTTPException(status_code=404, detail="Subtitle track not found")

        try:
            subtitle_path = await convert_subtitle_to_webvtt(
                media_id,
                media_path,
                subtitle_stream.index,
                cache_directory=cache_directory,
                ffmpeg_executable=ffmpeg_executable,
            )
        except SubtitleFfmpegUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Subtitle conversion is unavailable",
            ) from exc
        except SubtitleError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not convert subtitle to WebVTT",
            ) from exc
        return FileResponse(subtitle_path, media_type="text/vtt")

    return router
