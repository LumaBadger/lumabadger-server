"""HTTP media streaming routes."""

import mimetypes
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from lumabadger_server.api.dependencies import AuthDependency
from lumabadger_server.api.privacy import permission_denied_error
from lumabadger_server.api.ranges import (
    RangeNotSatisfiable,
    file_chunks,
    parse_range_header,
)
from lumabadger_server.core.browser import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourcePermissionError,
    SourceUnavailableError,
)
from lumabadger_server.media.probe import (
    MediaProbeResult,
    ProbeError,
    ProbeExecutableUnavailableError,
    probe_media,
)
from lumabadger_server.media.thumbnails import (
    ThumbnailError,
    ThumbnailFfmpegUnavailableError,
    get_or_create_thumbnail,
)

_SUPPORTED_MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
_THUMBNAIL_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
_MEDIA_TYPE_OVERRIDES = {".m4a": "audio/mp4"}


def _media_type_for(path: Path) -> str:
    """Return an AVPlayer-friendly media type for a local file."""
    override = _MEDIA_TYPE_OVERRIDES.get(path.suffix.lower())
    if override is not None:
        return override
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def create_media_router(
    browser: Browser,
    *,
    auth_dependency: AuthDependency,
    thumbnail_cache_directory: str | Path | None = None,
    thumbnail_max_dimension: int = 480,
    ffmpeg_executable: str = "ffmpeg",
    ffprobe_executable: str = "ffprobe",
) -> APIRouter:
    """Create routes for streaming media from configured sources."""
    router = APIRouter(dependencies=[Depends(auth_dependency)])

    @router.get("/api/v1/media/{media_id}", response_model=MediaProbeResult)
    async def get_media_metadata(media_id: str) -> MediaProbeResult:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc

        try:
            return await probe_media(media_path, ffprobe_executable=ffprobe_executable)
        except ProbeExecutableUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Media inspection is unavailable",
            ) from exc
        except ProbeError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not inspect media",
            ) from exc

    async def _thumbnail_for(media_id: str) -> FileResponse:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc

        if media_path.suffix.lower() not in _THUMBNAIL_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail=(
                    "Thumbnails are only available for video, audio, and image files"
                ),
            )

        async def thumbnail_duration() -> float | None:
            try:
                probe_result = await probe_media(
                    media_path, ffprobe_executable=ffprobe_executable
                )
            except ProbeError:
                return None
            return probe_result.duration_seconds

        try:
            thumbnail_path = await get_or_create_thumbnail(
                media_id,
                media_path,
                cache_directory=thumbnail_cache_directory,
                max_dimension=thumbnail_max_dimension,
                audio=media_path.suffix.lower() in AUDIO_EXTENSIONS,
                ffmpeg_executable=ffmpeg_executable,
                duration_provider=(
                    thumbnail_duration
                    if media_path.suffix.lower() in VIDEO_EXTENSIONS
                    else None
                ),
            )
        except ThumbnailFfmpegUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Thumbnail generation is unavailable",
            ) from exc
        except ThumbnailError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not generate thumbnail",
            ) from exc
        return FileResponse(thumbnail_path, media_type="image/jpeg")

    @router.get(
        "/api/v1/thumbnails/{media_id}.jpg",
        response_class=FileResponse,
        responses={
            200: {
                "description": "JPEG thumbnail",
                "content": {
                    "image/jpeg": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )
    async def get_thumbnail(media_id: str) -> FileResponse:
        return await _thumbnail_for(media_id)

    @router.get(
        "/api/v1/thumbnails/{media_id}",
        include_in_schema=False,
        deprecated=True,
    )
    async def get_thumbnail_legacy(
        media_id: str,
        size: int | None = None,
    ) -> FileResponse:
        del size
        return await _thumbnail_for(media_id)

    def _resolve_for_download(media_id: str) -> Path:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc

        try:
            media_path.stat()
        except PermissionError as exc:
            raise permission_denied_error(SourcePermissionError(media_path)) from exc
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        return media_path

    async def _download_for(media_id: str) -> FileResponse:
        media_path = _resolve_for_download(media_id)
        return FileResponse(
            media_path,
            media_type=_media_type_for(media_path),
            filename=media_path.name,
        )

    @router.get(
        "/api/v1/media/{media_id}/download",
        response_class=FileResponse,
        responses={
            200: {
                "description": "Original media file",
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    async def download_media(media_id: str) -> FileResponse:
        return await _download_for(media_id)

    @router.get(
        "/api/v1/download/{media_id}",
        include_in_schema=False,
        deprecated=True,
    )
    async def download_media_legacy(media_id: str) -> FileResponse:
        return await _download_for(media_id)

    @router.get(
        "/api/v1/media/{media_id}/stream",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "Full media body",
                "headers": {"Accept-Ranges": {"schema": {"type": "string"}}},
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            },
            206: {
                "description": "Partial media body",
                "headers": {
                    "Accept-Ranges": {"schema": {"type": "string"}},
                    "Content-Range": {"schema": {"type": "string"}},
                },
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            },
        },
    )
    def stream_media(media_id: str, request: Request) -> StreamingResponse:
        try:
            media_path = browser.get_media_path(media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        except SourcePermissionError as exc:
            raise permission_denied_error(exc) from exc

        if media_path.suffix.lower() not in _SUPPORTED_MEDIA_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="Direct play is not supported for this file type",
            )
        try:
            file_size = media_path.stat().st_size
        except PermissionError as exc:
            raise permission_denied_error(SourcePermissionError(media_path)) from exc
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        try:
            selected_range = parse_range_header(
                request.headers.get("range"),
                file_size,
            )
        except RangeNotSatisfiable as exc:
            raise HTTPException(
                status_code=416,
                detail="Requested byte range is not satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            ) from exc

        start = 0 if selected_range is None else selected_range.start
        end = file_size - 1 if selected_range is None else selected_range.end
        content_length = max(0, end - start + 1)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_length),
        }
        status_code = 200
        if selected_range is not None:
            status_code = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

        return StreamingResponse(
            file_chunks(media_path, start, end),
            status_code=status_code,
            media_type=_media_type_for(media_path),
            headers=headers,
        )

    return router
