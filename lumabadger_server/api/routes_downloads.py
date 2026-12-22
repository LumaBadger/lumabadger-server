"""HTTP routes for converted download artifacts."""

import mimetypes
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from lumabadger_server.api.capabilities import ClientCapabilities
from lumabadger_server.api.dependencies import AuthContext, AuthDependency
from lumabadger_server.api.ranges import (
    RangeNotSatisfiable,
    file_chunks,
    parse_range_header,
)
from lumabadger_server.core.browser import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourceUnavailableError,
)
from lumabadger_server.core.download_manager import (
    DEVICE_LIMIT,
    DISK_LOW,
    FFMPEG_UNAVAILABLE,
    QUEUE_FULL,
    DownloadJobResult,
    DownloadManager,
    DownloadRequest,
    DownloadRequestError,
)
from lumabadger_server.media.downloads import (
    DownloadError,
    resolve_download_profile,
)
from lumabadger_server.media.probe import (
    ProbeError,
    ProbeExecutableUnavailableError,
    probe_media,
)
from lumabadger_server.storage.repository import DownloadJob

CONVERTIBLE_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS


class DownloadCreateRequest(BaseModel):
    """A client request to convert a media item for offline playback."""

    model_config = ConfigDict(extra="forbid")

    media_id: str
    quality: Literal["480p", "720p", "1080p"] | None = None
    client_capabilities: ClientCapabilities = Field(default_factory=ClientCapabilities)


DownloadStatus = Literal[
    "queued", "converting", "ready", "failed", "canceled", "expired"
]


class DownloadJobResponse(BaseModel):
    """Serialized conversion job state."""

    id: str
    media_id: str
    status: DownloadStatus
    profile: str
    extension: str
    progress: float | None
    size_bytes: int | None
    error_code: str | None
    error_message: str | None
    created_at: int
    updated_at: int
    ready_at: int | None
    expires_at: int | None
    file_url: str | None


class DownloadListing(BaseModel):
    """One page of a device's conversion jobs."""

    items: list[DownloadJobResponse]
    total: int = 0
    offset: int = 0
    limit: int = 200
    has_more: bool = False


def create_downloads_router(
    browser: Browser,
    download_manager: DownloadManager,
    *,
    auth_dependency: AuthDependency,
    ffprobe_executable: str = "ffprobe",
) -> APIRouter:
    """Create routes for requesting and retrieving converted downloads."""
    router = APIRouter(
        prefix="/api/v1/downloads",
        tags=["downloads"],
        dependencies=[Depends(auth_dependency)],
    )

    def _device_id(context: AuthContext | None) -> str:
        if context is None:
            raise HTTPException(status_code=401, detail="Pairing is required")
        return context.device_id

    async def _require_job(device_id: str, job_id: str) -> DownloadJob:
        job = await download_manager.get_job(device_id, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Download job not found")
        if job.status == "expired":
            raise HTTPException(status_code=410, detail="Download has expired")
        return job

    @router.post(
        "",
        status_code=202,
        response_model=DownloadJobResponse,
        responses={
            200: {
                "model": DownloadJobResponse,
                "description": "Existing active job reused",
                "headers": {"Location": {"schema": {"type": "string"}}},
            },
            202: {
                "model": DownloadJobResponse,
                "description": "New conversion job queued",
                "headers": {"Location": {"schema": {"type": "string"}}},
            },
        },
    )
    async def create_download(
        payload: DownloadCreateRequest,
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> Response:
        device_id = _device_id(context)
        try:
            media_path = browser.get_media_path(payload.media_id)
        except PathOutsideSourceError as exc:
            raise HTTPException(
                status_code=403,
                detail="Media path is outside the configured source",
            ) from exc
        except (InvalidIdentifierError, SourceUnavailableError) as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        if media_path.suffix.lower() not in CONVERTIBLE_EXTENSIONS:
            raise HTTPException(status_code=415, detail="Media cannot be converted")
        try:
            source_stat = media_path.stat()
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Media not found") from exc

        try:
            probe_result = await probe_media(
                media_path, ffprobe_executable=ffprobe_executable
            )
        except ProbeExecutableUnavailableError as exc:
            raise HTTPException(
                status_code=503, detail="Media probing is unavailable"
            ) from exc
        except ProbeError as exc:
            raise HTTPException(
                status_code=422, detail="Media could not be inspected"
            ) from exc

        try:
            profile = resolve_download_profile(
                probe_result,
                video_codecs=payload.client_capabilities.video_codecs,
                audio_codecs=payload.client_capabilities.audio_codecs,
                containers=payload.client_capabilities.containers,
                quality=payload.quality,
            )
        except DownloadError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            result: DownloadJobResult = await download_manager.request_job(
                DownloadRequest(
                    device_id=device_id,
                    media_id=payload.media_id,
                    media_path=media_path,
                    source_stat=source_stat,
                    probe_result=probe_result,
                    profile=profile,
                )
            )
        except DownloadRequestError as exc:
            raise _request_error(exc) from exc

        headers = {"Location": f"/api/v1/downloads/{result.job.id}"}
        return _json_response(
            _serialize(result.job),
            status_code=202 if result.created else 200,
            headers=headers,
        )

    @router.get("", response_model=DownloadListing)
    async def list_downloads(
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> DownloadListing:
        device_id = _device_id(context)
        jobs = await download_manager.list_jobs(
            device_id,
            limit=limit,
            offset=offset,
        )
        total = await download_manager.count_jobs(device_id)
        items = [_serialize(job) for job in jobs]
        return DownloadListing(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
            has_more=offset + len(items) < total,
        )

    @router.get("/{job_id}", response_model=DownloadJobResponse)
    async def get_download(
        job_id: str,
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> DownloadJobResponse:
        return _serialize(await _require_job(_device_id(context), job_id))

    @router.get(
        "/{job_id}/file",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "Full artifact body",
                "headers": {
                    "Accept-Ranges": {"schema": {"type": "string"}},
                    "Content-Disposition": {"schema": {"type": "string"}},
                },
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            },
            206: {
                "description": "Partial artifact body",
                "headers": {
                    "Accept-Ranges": {"schema": {"type": "string"}},
                    "Content-Disposition": {"schema": {"type": "string"}},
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
    async def get_download_file(
        job_id: str,
        request: Request,
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> StreamingResponse:
        job = await _require_job(_device_id(context), job_id)
        if job.status == "expired":
            raise HTTPException(status_code=410, detail="Download has expired")
        if job.status != "ready":
            headers = (
                {"Retry-After": "2"} if job.status in {"queued", "converting"} else None
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": job.error_code or "NOT_READY",
                    "message": job.error_message or "Download is not ready",
                },
                headers=headers,
            )
        if job.output_path is None:
            raise HTTPException(status_code=410, detail="Download has expired")
        artifact_path = Path(job.output_path)
        try:
            file_size = artifact_path.stat().st_size
        except OSError as exc:
            raise HTTPException(
                status_code=410, detail="Download artifact is no longer available"
            ) from exc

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
            "Content-Disposition": (
                f'attachment; filename="{job.media_id}.{job.extension}"'
            ),
        }
        status_code = 200
        if selected_range is not None:
            status_code = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

        def stream() -> Iterator[bytes]:
            download_manager.stream_opened(job.id)
            try:
                yield from file_chunks(artifact_path, start, end)
            finally:
                download_manager.stream_closed(job.id)

        return StreamingResponse(
            stream(),
            status_code=status_code,
            media_type=_media_type_for(artifact_path),
            headers=headers,
        )

    @router.post("/{job_id}/acknowledge", status_code=204)
    async def acknowledge_download(
        job_id: str,
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> Response:
        device_id = _device_id(context)
        if not await download_manager.acknowledge(device_id, job_id):
            await _require_job(device_id, job_id)
            raise HTTPException(
                status_code=409, detail="Download is not ready to acknowledge"
            )
        return Response(status_code=204)

    @router.delete("/{job_id}", status_code=204)
    async def delete_download(
        job_id: str,
        context: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> Response:
        if not await download_manager.delete(_device_id(context), job_id):
            raise HTTPException(status_code=404, detail="Download job not found")
        return Response(status_code=204)

    return router


def _serialize(job: DownloadJob) -> DownloadJobResponse:
    file_url = f"/api/v1/downloads/{job.id}/file" if job.status == "ready" else None
    return DownloadJobResponse(
        id=job.id,
        media_id=job.media_id,
        status=cast(DownloadStatus, job.status),
        profile=job.profile,
        extension=job.extension,
        progress=job.progress,
        size_bytes=job.size_bytes,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        updated_at=job.updated_at,
        ready_at=job.ready_at,
        expires_at=job.expires_at,
        file_url=file_url,
    )


def _request_error(error: DownloadRequestError) -> HTTPException:
    if error.code in {QUEUE_FULL, DEVICE_LIMIT}:
        return HTTPException(
            status_code=429,
            detail={"code": error.code, "message": error.message},
            headers={"Retry-After": "10"},
        )
    if error.code in {FFMPEG_UNAVAILABLE, DISK_LOW}:
        return HTTPException(
            status_code=503,
            detail={"code": error.code, "message": error.message},
        )
    return HTTPException(
        status_code=422,
        detail={"code": error.code, "message": error.message},
    )


def _json_response(
    body: DownloadJobResponse,
    *,
    status_code: int,
    headers: dict[str, str],
) -> Response:
    return JSONResponse(
        content=body.model_dump(),
        status_code=status_code,
        headers=headers,
    )


def _media_type_for(path: Path) -> str:
    if path.suffix.lower() == ".m4a":
        return "audio/mp4"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"
