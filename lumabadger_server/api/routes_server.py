"""HTTP routes for server information and advertised endpoints."""

import ipaddress
from collections.abc import Callable
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from lumabadger_server import __version__
from lumabadger_server.api.dependencies import AuthDependency
from lumabadger_server.config import AppConfig
from lumabadger_server.core.conversion_readiness import ConversionReadiness
from lumabadger_server.core.security import PairingManager
from lumabadger_server.discovery.bonjour import (
    local_hostname,
    local_ipv4_addresses,
    server_id_for,
)

CAPABILITY_VERSION = 6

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


class ServerEndpoint(BaseModel):
    url: str
    kind: Literal["external", "bonjour", "lan"]
    label: str


class ServerEndpoints(BaseModel):
    server_id: str
    endpoints: list[ServerEndpoint]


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
    auth_dependency: AuthDependency,
    conversion_readiness: Callable[[], ConversionReadiness],
) -> APIRouter:
    """Create the server information and advertised endpoint routes."""
    router = APIRouter()

    @router.get("/api/v1/server/info", response_model=ServerInfo)
    async def get_server_info() -> ServerInfo:
        capabilities = [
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
            "server_endpoints",
            "history",
            "resume",
            "download",
        ]
        if conversion_readiness().ready:
            capabilities.extend(["download_jobs", "download_quality_renditions"])
        return ServerInfo(
            name=config.server.name,
            server_id=server_id_for(config.server.name),
            version=__version__,
            pairing_required=True,
            pairing_available=await pairing_manager.has_active_pin(),
            capability_version=CAPABILITY_VERSION,
            capabilities=capabilities,
            audio_capabilities=AudioCapabilities(
                containers=NATIVE_AUDIO_CONTAINERS,
                codecs=NATIVE_AUDIO_CODECS,
            ),
        )

    @router.get(
        "/api/v1/server/endpoints",
        response_model=ServerEndpoints,
        dependencies=[Depends(auth_dependency)],
    )
    async def get_server_endpoints() -> ServerEndpoints:
        return ServerEndpoints(
            server_id=server_id_for(config.server.name),
            endpoints=_advertised_endpoints(config),
        )

    return router


def _advertised_endpoints(config: AppConfig) -> list[ServerEndpoint]:
    endpoints: list[ServerEndpoint] = []
    for url in config.network.advertised_urls:
        host = urlsplit(url).hostname or url
        endpoints.append(ServerEndpoint(url=url, kind="external", label=host))
    if not _binds_network_interface(config.server.bind_address):
        return endpoints
    port = config.server.port
    if config.network.local_discovery:
        hostname = local_hostname().rstrip(".")
        endpoints.append(
            ServerEndpoint(
                url=f"http://{hostname}:{port}",
                kind="bonjour",
                label="Bonjour",
            )
        )
    for address in local_ipv4_addresses():
        endpoints.append(
            ServerEndpoint(
                url=f"http://{address}:{port}",
                kind="lan",
                label="Home LAN",
            )
        )
    return endpoints


def _binds_network_interface(bind_address: str) -> bool:
    candidate = bind_address.strip()
    if candidate == "localhost":
        return False
    try:
        return not ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return True
