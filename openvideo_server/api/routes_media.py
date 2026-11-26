"""HTTP media streaming routes."""

import mimetypes
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from openvideo_server.api.dependencies import AuthDependency
from openvideo_server.core.browser import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceUnavailableError,
)
from openvideo_server.media.downloads import (
    DownloadError,
    DownloadFfmpegUnavailableError,
    prepare_offline_download,
)
from openvideo_server.media.probe import (
    MediaProbeResult,
    ProbeError,
    ProbeExecutableUnavailableError,
    probe_media,
)
from openvideo_server.media.thumbnails import (
    ThumbnailError,
    ThumbnailFfmpegUnavailableError,
    get_or_create_thumbnail,
)

_RANGE_PATTERN = re.compile(r"bytes=(\d*)-(\d*)", re.IGNORECASE)
_SUPPORTED_MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
_THUMBNAIL_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
_CHUNK_SIZE = 64 * 1024
_MEDIA_TYPE_OVERRIDES = {".m4a": "audio/mp4"}


class RangeNotSatisfiable(ValueError):
    """Raised when an HTTP byte range cannot be served."""


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int


def parse_range_header(range_header: str | None, file_size: int) -> ByteRange | None:
    """Parse one RFC-style byte range, including open-ended and suffix ranges."""
    if file_size < 0:
        raise ValueError("file_size cannot be negative")
    if range_header is None:
        return None

    match = _RANGE_PATTERN.fullmatch(range_header.strip())
    if match is None or file_size == 0:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")

    first, last = match.groups()
    if not first and not last:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")
    try:
        if not first:
            suffix_length = int(last)
            if suffix_length == 0:
                raise RangeNotSatisfiable("Requested byte range is not satisfiable")
            start = max(file_size - suffix_length, 0)
            end = file_size - 1
        else:
            start = int(first)
            end = file_size - 1 if not last else min(int(last), file_size - 1)
    except ValueError as exc:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable") from exc

    if start >= file_size or end < start:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")
    return ByteRange(start=start, end=end)


def _media_type_for(path: Path) -> str:
    """Return an AVPlayer-friendly media type for a local file."""
    override = _MEDIA_TYPE_OVERRIDES.get(path.suffix.lower())
    if override is not None:
        return override
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _file_chunks(path: Path, start: int, end: int) -> Iterator[bytes]:
    with path.open("rb") as media_file:
        media_file.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = media_file.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                return
            yield chunk
            remaining -= len(chunk)


def create_media_router(
    browser: Browser,
    *,
    auth_dependency: AuthDependency,
    thumbnail_cache_directory: str | Path | None = None,
    thumbnail_max_dimension: int = 480,
    download_cache_directory: str | Path | None = None,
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

    @router.get("/api/v1/thumbnails/{media_id}.jpg")
    async def get_thumbnail(media_id: str) -> FileResponse:
        return await _thumbnail_for(media_id)

    @router.get("/api/v1/thumbnails/{media_id}", include_in_schema=False)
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

        try:
            media_path.stat()
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc
        return media_path

    async def _download_for(media_id: str, target_format: str | None) -> FileResponse:
        media_path = _resolve_for_download(media_id)

        if target_format is not None:
            normalized_format = target_format.strip().casefold().lstrip(".")
            if normalized_format not in {"mp4", "m4v"}:
                raise HTTPException(
                    status_code=422,
                    detail="Download format must be mp4 or m4v",
                )
            try:
                download_path = await prepare_offline_download(
                    media_id,
                    media_path,
                    normalized_format,
                    cache_directory=download_cache_directory,
                    ffmpeg_executable=ffmpeg_executable,
                )
            except DownloadFfmpegUnavailableError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="Download conversion is unavailable",
                ) from exc
            except DownloadError as exc:
                raise HTTPException(
                    status_code=422,
                    detail="Could not prepare offline download",
                ) from exc
            return FileResponse(
                download_path,
                media_type="video/mp4",
                filename=f"{media_path.stem}.{normalized_format}",
            )

        return FileResponse(
            media_path,
            media_type=_media_type_for(media_path),
            filename=media_path.name,
        )

    @router.get("/api/v1/media/{media_id}/download")
    async def download_media(
        media_id: str,
        format: str | None = None,
    ) -> FileResponse:
        return await _download_for(media_id, format)

    @router.get("/api/v1/download/{media_id}", include_in_schema=False)
    async def download_media_legacy(
        media_id: str,
        format: str | None = None,
    ) -> FileResponse:
        return await _download_for(media_id, format)

    @router.get("/api/v1/media/{media_id}/stream")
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

        if media_path.suffix.lower() not in _SUPPORTED_MEDIA_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="Direct play is not supported for this file type",
            )
        try:
            file_size = media_path.stat().st_size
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
            _file_chunks(media_path, start, end),
            status_code=status_code,
            media_type=_media_type_for(media_path),
            headers=headers,
        )

    return router
