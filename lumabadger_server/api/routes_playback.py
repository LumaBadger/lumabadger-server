"""HTTP routes for HLS playback sessions."""

import logging
import mimetypes
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from lumabadger_server.api.capabilities import ClientCapabilities
from lumabadger_server.api.dependencies import AuthContext, AuthDependency
from lumabadger_server.api.privacy import permission_denied_error
from lumabadger_server.core.browser import (
    IMAGE_EXTENSIONS,
    Browser,
    InvalidIdentifierError,
    PathOutsideSourceError,
    SourcePermissionError,
    SourceUnavailableError,
)
from lumabadger_server.core.session_manager import (
    HlsSessionManager,
    SessionCapacityError,
    SessionNotFoundError,
    SessionNotReadyError,
    TranscodeError,
    can_remux,
)
from lumabadger_server.media.probe import (
    MediaProbeResult,
    ProbeError,
    ProbeExecutableUnavailableError,
    probe_media,
)
from lumabadger_server.media.subtitles import discover_sidecar_subtitles
from lumabadger_server.storage.db import connect_database
from lumabadger_server.storage.repository import get_playback_progress

logger = logging.getLogger(__name__)


def _playback_failure_detail(
    session_manager: HlsSessionManager,
    session_id: str,
) -> str:
    """Describe a playback failure, including a bounded ffmpeg stderr tail."""
    try:
        error = session_manager.get_session_status(session_id).error
    except (SessionNotFoundError, TranscodeError):
        error = None
    if not error:
        return "HLS transcoding failed"
    return error


_AVPLAYER_FORMAT_CONTAINERS: dict[str, frozenset[str]] = {
    "mov": frozenset({"mov", "mp4", "m4v", "m4a", "3gp"}),
    "mp4": frozenset({"mp4", "m4v", "mov", "m4a", "3gp"}),
    "m4a": frozenset({"m4a", "mp4", "m4v"}),
    "m4v": frozenset({"m4v", "mp4", "mov"}),
    "3gp": frozenset({"3gp", "3g2"}),
    "3g2": frozenset({"3g2", "3gp"}),
    "mj2": frozenset({"mj2", "mov"}),
    "mp3": frozenset({"mp3"}),
    "wav": frozenset({"wav"}),
    "aiff": frozenset({"aiff", "aif"}),
    "flac": frozenset({"flac"}),
    "caf": frozenset({"caf"}),
    "aac": frozenset({"aac", "adts", "adts_aac"}),
    "adts": frozenset({"adts", "adts_aac", "aac"}),
    "ogg": frozenset({"ogg", "oga", "opus"}),
    "opus": frozenset({"opus", "ogg", "oga"}),
}

_AVPLAYER_UNSUPPORTED_FORMAT_NAMES = frozenset(
    {"matroska", "webm", "avi", "asf", "wmv", "flv"}
)
_AVPLAYER_UNSUPPORTED_EXTENSIONS = frozenset({".mkv", ".webm", ".avi", ".wmv", ".flv"})


class PlaybackSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: str
    client_capabilities: ClientCapabilities = Field(default_factory=ClientCapabilities)
    quality: Literal["480p", "720p", "1080p"] | None = None
    start_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)


class PlaybackSubtitleTrack(BaseModel):
    id: str
    kind: Literal["embedded", "sidecar"]
    language: str | None = None
    label: str | None = None
    codec: str | None = None
    url: str


class DirectPlaybackResponse(BaseModel):
    mode: Literal["direct"]
    stream_url: str
    duration_seconds: float | None = None
    resume_position_seconds: float = 0
    subtitle_tracks: list[PlaybackSubtitleTrack] = Field(default_factory=list)


class HlsPlaybackResponse(BaseModel):
    mode: Literal["hls"]
    session_id: str
    playlist_url: str
    video_encoder: str
    remux: bool = False
    audio_only: bool = False
    start_seconds: float = 0
    duration_seconds: float | None = None
    resume_position_seconds: float = 0
    subtitle_tracks: list[PlaybackSubtitleTrack] = Field(default_factory=list)


PlaybackSessionResponse = Annotated[
    DirectPlaybackResponse | HlsPlaybackResponse,
    Field(discriminator="mode"),
]


class PlaybackSessionStatus(BaseModel):
    session_id: str
    state: Literal["starting", "transcoding", "completed", "failed"]
    start_seconds: float
    produced_seconds: float
    target_duration: int | None = None
    endlist: bool
    expires_in_seconds: float
    error: str | None = Field(
        default=None,
        description=(
            "Encoder failure detail when `state` is `failed`. For an encoder\n"
            "crash this is the failure summary followed by a bounded tail of the\n"
            "ffmpeg stderr output (paths are redacted).\n"
        ),
    )


def create_playback_router(
    browser: Browser,
    session_manager: HlsSessionManager,
    *,
    auth_dependency: AuthDependency,
    database_path: str | Path | None = None,
    ffprobe_executable: str = "ffprobe",
) -> APIRouter:
    """Create routes for starting and serving isolated HLS sessions."""
    router = APIRouter(dependencies=[Depends(auth_dependency)])

    @router.post(
        "/api/v1/playback/session",
        response_model=PlaybackSessionResponse,
        status_code=201,
    )
    async def create_session(
        request: PlaybackSessionRequest,
        device: Annotated[AuthContext | None, Depends(auth_dependency)],
    ) -> PlaybackSessionResponse:
        try:
            media_path = browser.get_media_path(request.media_id)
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
            probe_result = await probe_media(
                media_path, ffprobe_executable=ffprobe_executable
            )
        except ProbeExecutableUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Media inspection is unavailable",
            ) from exc
        except ProbeError as exc:
            raise HTTPException(
                status_code=422,
                detail="Could not inspect media for playback",
            ) from exc

        duration_seconds = probe_result.duration_seconds
        subtitle_tracks = _subtitle_tracks(
            request.media_id,
            media_path,
            probe_result,
        )
        resume_position_seconds = await _resume_position(
            database_path,
            request.media_id,
            device.device_id if device is not None else None,
        )

        direct_play = request.client_capabilities.has_any and _supports_direct_play(
            probe_result,
            request.client_capabilities,
            media_path,
        )
        if direct_play:
            logger.info(
                "Playback %s selected direct play (device=%s)",
                request.media_id,
                device.device_id if device is not None else "unknown",
            )
            return DirectPlaybackResponse(
                mode="direct",
                stream_url=f"/api/v1/media/{request.media_id}/stream",
                duration_seconds=duration_seconds,
                resume_position_seconds=resume_position_seconds,
                subtitle_tracks=subtitle_tracks,
            )
        logger.debug(
            "Playback %s requires HLS (device=%s, format=%s)",
            request.media_id,
            device.device_id if device is not None else "unknown",
            probe_result.format_name,
        )

        if media_path.suffix.lower() in IMAGE_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail="Playback is not supported for image files",
            )

        video_stream = probe_result.primary_video_stream()
        audio_stream = next(
            (stream for stream in probe_result.streams if stream.codec_type == "audio"),
            None,
        )
        audio_only = video_stream is None
        if audio_only and audio_stream is None:
            raise HTTPException(
                status_code=415,
                detail="Playback is not supported for this file",
            )

        try:
            session = await session_manager.start_session(
                media_path,
                quality=request.quality,
                start_seconds=request.start_seconds,
                audio_only=audio_only,
                remux=not audio_only and can_remux(probe_result),
                width=video_stream.width if video_stream is not None else None,
                height=video_stream.height if video_stream is not None else None,
                source_video_codec=(
                    video_stream.codec_name if video_stream is not None else None
                ),
                source_audio_codec=(
                    audio_stream.codec_name if audio_stream is not None else None
                ),
                duration_seconds=probe_result.duration_seconds,
            )
        except SessionCapacityError as exc:
            raise HTTPException(
                status_code=429,
                detail="Too many simultaneous playback sessions",
                headers={"Retry-After": "5"},
            ) from exc
        except TranscodeError as exc:
            raise HTTPException(
                status_code=503,
                detail="Could not start HLS transcoding",
            ) from exc
        return HlsPlaybackResponse(
            mode="hls",
            session_id=session.id,
            playlist_url=f"/api/v1/playback/{session.id}/master.m3u8",
            video_encoder=session.video_encoder,
            remux=session.remux,
            audio_only=session.audio_only,
            start_seconds=session.start_seconds,
            duration_seconds=duration_seconds,
            resume_position_seconds=resume_position_seconds,
            subtitle_tracks=subtitle_tracks,
        )

    async def _playlist_response(session_id: str, media_playlist: bool) -> Response:
        kind = "media" if media_playlist else "master"
        logger.debug("HLS %s playlist requested (session=%s)", kind, session_id)
        try:
            if media_playlist:
                await session_manager.wait_for_playlist_start(session_id)
                playlist = session_manager.get_media_playlist(session_id)
            else:
                playlist = session_manager.get_playlist(session_id)
        except SessionNotReadyError as exc:
            logger.debug("HLS %s playlist not ready (session=%s)", kind, session_id)
            raise HTTPException(
                status_code=503,
                detail="HLS playlist is not ready",
                headers={"Retry-After": "1"},
            ) from exc
        except SessionNotFoundError as exc:
            logger.debug(
                "HLS %s playlist session not found (session=%s)", kind, session_id
            )
            raise HTTPException(
                status_code=404, detail="Playback session not found"
            ) from exc
        except TranscodeError as exc:
            logger.debug(
                "HLS %s playlist transcode failure (session=%s): %s",
                kind,
                session_id,
                exc,
            )
            raise HTTPException(
                status_code=502,
                detail=_playback_failure_detail(session_manager, session_id),
            ) from exc
        logger.debug(
            "HLS %s playlist served (session=%s, bytes=%d)",
            kind,
            session_id,
            len(playlist.encode("utf-8")),
        )
        return Response(
            content=playlist,
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-cache"},
        )

    @router.get(
        "/api/v1/playback/{session_id}/master.m3u8",
        response_class=Response,
        responses={
            200: {
                "description": "HLS master playlist",
                "headers": {"Cache-Control": {"schema": {"type": "string"}}},
                "content": {
                    "application/vnd.apple.mpegurl": {"schema": {"type": "string"}}
                },
            }
        },
    )
    async def get_playlist(session_id: str) -> Response:
        return await _playlist_response(session_id, media_playlist=False)

    @router.get(
        "/api/v1/playback/{session_id}/stream.m3u8",
        response_class=Response,
        responses={
            200: {
                "description": "HLS media playlist",
                "headers": {"Cache-Control": {"schema": {"type": "string"}}},
                "content": {
                    "application/vnd.apple.mpegurl": {"schema": {"type": "string"}}
                },
            }
        },
    )
    async def get_media_playlist(session_id: str) -> Response:
        return await _playlist_response(session_id, media_playlist=True)

    @router.get(
        "/api/v1/playback/{session_id}",
        response_model=PlaybackSessionStatus,
    )
    def get_session_status(session_id: str) -> PlaybackSessionStatus:
        try:
            status = session_manager.get_session_status(session_id)
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail="Playback session not found"
            ) from exc
        except TranscodeError as exc:
            raise HTTPException(
                status_code=502, detail="HLS transcoding failed"
            ) from exc
        return PlaybackSessionStatus(
            session_id=status.session_id,
            state=status.state,
            start_seconds=status.start_seconds,
            produced_seconds=status.produced_seconds,
            target_duration=status.target_duration,
            endlist=status.endlist,
            expires_in_seconds=status.expires_in_seconds,
            error=status.error,
        )

    @router.get(
        "/api/v1/playback/{session_id}/{segment_name}",
        response_class=FileResponse,
        responses={
            200: {
                "description": "HLS segment",
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    def get_segment(
        session_id: str, segment_name: str, request: Request
    ) -> FileResponse:
        requested_range = request.headers.get("range")
        logger.debug(
            "HLS segment requested (session=%s, segment=%s, range=%s)",
            session_id,
            segment_name,
            requested_range or "none",
        )
        try:
            segment_path = session_manager.get_segment_path(session_id, segment_name)
        except SessionNotReadyError as exc:
            logger.debug(
                "HLS segment not ready (session=%s, segment=%s)",
                session_id,
                segment_name,
            )
            raise HTTPException(
                status_code=503,
                detail="HLS segment is not ready",
                headers={"Retry-After": "1"},
            ) from exc
        except SessionNotFoundError as exc:
            logger.debug(
                "HLS segment not found (session=%s, segment=%s)",
                session_id,
                segment_name,
            )
            raise HTTPException(
                status_code=404, detail="HLS segment not found"
            ) from exc
        except TranscodeError as exc:
            logger.debug(
                "HLS segment transcode failure (session=%s, segment=%s)",
                session_id,
                segment_name,
            )
            raise HTTPException(
                status_code=502, detail="HLS transcoding failed"
            ) from exc
        suffix = segment_path.suffix.casefold()
        media_type = (
            "video/mp4"
            if suffix in {".m4s", ".mp4"}
            else mimetypes.guess_type(segment_path.name)[0] or "video/mp2t"
        )
        try:
            segment_size = segment_path.stat().st_size
        except OSError:
            segment_size = None
        logger.debug(
            "HLS segment served (session=%s, segment=%s, bytes=%s, type=%s, range=%s)",
            session_id,
            segment_name,
            "unknown" if segment_size is None else segment_size,
            media_type,
            requested_range or "none",
        )
        return FileResponse(segment_path, media_type=media_type)

    @router.delete(
        "/api/v1/playback/{session_id}",
        status_code=204,
        response_class=Response,
    )
    async def delete_session(session_id: str) -> Response:
        try:
            await session_manager.close_session(session_id)
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail="Playback session not found"
            ) from exc
        return Response(status_code=204)

    return router


def _supports_direct_play(
    media: MediaProbeResult,
    client: ClientCapabilities,
    media_path: Path,
) -> bool:
    if media_path.suffix.casefold() in _AVPLAYER_UNSUPPORTED_EXTENSIONS:
        return False
    format_names = {
        name.strip() for name in (media.format_name or "").casefold().split(",")
    }
    if format_names.intersection(_AVPLAYER_UNSUPPORTED_FORMAT_NAMES):
        return False
    supported_containers: set[str] = set()
    for name in format_names:
        supported_containers.update(_AVPLAYER_FORMAT_CONTAINERS.get(name, frozenset()))
    if not supported_containers:
        return False
    if not supported_containers.intersection(client.containers):
        return False

    video_codecs = [
        stream.codec_name
        for stream in media.streams
        if stream.codec_type == "video" and not stream.attached_pic
    ]
    audio_codecs = [
        stream.codec_name for stream in media.streams if stream.codec_type == "audio"
    ]
    if not video_codecs and not audio_codecs:
        return False
    return all(
        _codec_is_supported(codec, client.video_codecs) for codec in video_codecs
    ) and all(_codec_is_supported(codec, client.audio_codecs) for codec in audio_codecs)


def _codec_is_supported(codec: str | None, supported: set[str]) -> bool:
    """Match a probed codec against a client capability, including PCM family."""
    if codec is None:
        return False
    normalized = codec.casefold()
    if normalized in supported:
        return True
    if normalized.startswith("pcm_"):
        return "pcm" in supported
    return False


async def _resume_position(
    database_path: str | Path | None,
    media_id: str,
    device_id: str | None,
) -> float:
    if database_path is None:
        return 0
    async with connect_database(database_path) as database:
        progress = await get_playback_progress(database, media_id, device_id)
    if progress is None or progress.completed:
        return 0
    return max(0.0, progress.position_seconds)


def _subtitle_tracks(
    media_id: str,
    media_path: Path,
    probe_result: MediaProbeResult,
) -> list[PlaybackSubtitleTrack]:
    tracks: list[PlaybackSubtitleTrack] = []
    for stream in probe_result.streams:
        if stream.codec_type != "subtitle":
            continue
        tracks.append(
            PlaybackSubtitleTrack(
                id=str(stream.index),
                kind="embedded",
                language=stream.language,
                label=stream.title or stream.language,
                codec=stream.codec_name,
                url=f"/api/v1/subtitles/{media_id}/{stream.index}.vtt",
            )
        )
    for sidecar in discover_sidecar_subtitles(media_path):
        tracks.append(
            PlaybackSubtitleTrack(
                id=f"sidecar:{sidecar.index}",
                kind="sidecar",
                language=sidecar.language,
                label=sidecar.label,
                codec=sidecar.codec,
                url=(f"/api/v1/subtitles/{media_id}/sidecar/{sidecar.index}.vtt"),
            )
        )
    return tracks
