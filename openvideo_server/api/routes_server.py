"""HTTP routes for server information."""

from fastapi import APIRouter
from pydantic import BaseModel

from openvideo_server import __version__
from openvideo_server.config import AppConfig
from openvideo_server.core.security import PairingManager


class ServerInfo(BaseModel):
    name: str
    version: str
    pairing_required: bool
    pairing_available: bool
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
            version=__version__,
            pairing_required=config.network.require_pairing,
            pairing_available=await pairing_manager.has_active_pin(),
            capabilities=[
                "source_browsing",
                "media_metadata",
                "thumbnails",
                "direct_play",
                "hls_transcoding",
                "webvtt_subtitles",
                "device_pairing",
            ],
        )

    return router
