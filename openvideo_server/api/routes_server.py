"""HTTP routes for server information."""

from fastapi import APIRouter
from pydantic import BaseModel

from openvideo_server import __version__
from openvideo_server.config import AppConfig
from openvideo_server.core.security import PairingManager
from openvideo_server.discovery.bonjour import server_id_for

CAPABILITY_VERSION = 2


class ServerInfo(BaseModel):
    name: str
    server_id: str
    version: str
    pairing_required: bool
    pairing_available: bool
    capability_version: int
    capabilities: list[str]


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
                "direct_play",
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
        )

    return router
