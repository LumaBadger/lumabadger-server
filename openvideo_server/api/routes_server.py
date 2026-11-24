"""HTTP routes for server information."""

from fastapi import APIRouter
from pydantic import BaseModel

from openvideo_server import __version__
from openvideo_server.config import AppConfig
from openvideo_server.core.security import PairingManager
from openvideo_server.discovery.bonjour import server_id_for

CAPABILITY_VERSION = 3

NATIVE_AUDIO_CONTAINERS = [
    "aac",
    "adts",
    "aif",
    "aiff",
    "caf",
    "m4a",
    "mp3",
    "wav",
]
NATIVE_AUDIO_CODECS = [
    "aac",
    "alac",
    "mp3",
    "pcm_s16be",
    "pcm_s24be",
    "pcm_s32be",
    "pcm_f32be",
    "pcm_s16le",
    "pcm_s24le",
    "pcm_s32le",
    "pcm_f32le",
]


class AudioCapabilities(BaseModel):
    containers: list[str]
    codecs: list[str]


class ServerInfo(BaseModel):
    name: str
    server_id: str
    version: str
    pairing_required: bool
    pairing_available: bool
    capability_version: int
    capabilities: list[str]
    audio_capabilities: AudioCapabilities


def create_server_router(
    config: AppConfig,
    pairing_manager: PairingManager,
) -> APIRouter:
    """Create the public server information route."""
    router = APIRouter()

    @router.get("/api/v1/server/info", response_model=ServerInfo)
    async def get_server_info() -> ServerInfo:
        return ServerInfo(
            name=config.server.name,
            server_id=server_id_for(config.server.name),
            version=__version__,
            pairing_required=config.network.require_pairing,
            pairing_available=await pairing_manager.has_active_pin(),
            capability_version=CAPABILITY_VERSION,
            capabilities=[
                "source_browsing",
                "pagination",
                "media_metadata",
                "thumbnails",
                "image_thumbnails",
                "images",
                "audio_artwork",
                "audio_playback",
                "direct_play",
                "audio_direct_play",
                "hls_transcoding",
                "hls_variants",
                "quality_selection",
                "audio_transcoding",
                "remux",
                "webvtt_subtitles",
                "sidecar_subtitles",
                "device_pairing",
                "history",
                "resume",
                "download",
                "offline_download",
            ],
            audio_capabilities=AudioCapabilities(
                containers=NATIVE_AUDIO_CONTAINERS,
                codecs=NATIVE_AUDIO_CODECS,
            ),
        )

    return router
