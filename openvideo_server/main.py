"""FastAPI application factory."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from openvideo_server import __version__
from openvideo_server.api.dependencies import create_auth_dependency
from openvideo_server.api.routes_auth import create_auth_router
from openvideo_server.api.routes_history import create_history_router
from openvideo_server.api.routes_media import create_media_router
from openvideo_server.api.routes_playback import create_playback_router
from openvideo_server.api.routes_server import create_server_router
from openvideo_server.api.routes_sources import create_sources_router
from openvideo_server.api.routes_subtitles import create_subtitle_router
from openvideo_server.config import AppConfig
from openvideo_server.core.browser import Browser
from openvideo_server.core.security import PairingManager
from openvideo_server.core.session_manager import HlsSessionManager
from openvideo_server.discovery.bonjour import BonjourAdvertiser
from openvideo_server.storage.db import default_database_path, initialize_database

LOGGER = logging.getLogger(__name__)


def create_app(
    config: AppConfig,
    database_path: str | Path | None = None,
    transcode_root: str | Path | None = None,
    subtitle_cache_directory: str | Path | None = None,
    thumbnail_cache_directory: str | Path | None = None,
    enable_local_discovery: bool = False,
) -> FastAPI:
    """Create the API application and initialize storage at startup."""
    resolved_database_path = (
        default_database_path() if database_path is None else database_path
    )
    browser = Browser(config.sources)
    session_manager = HlsSessionManager(config.playback, transcode_root)
    pairing_manager = PairingManager()
    auth_dependency = create_auth_dependency(
        resolved_database_path,
        require_pairing=config.network.require_pairing,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        await initialize_database(resolved_database_path)
        advertiser: BonjourAdvertiser | None = None
        if enable_local_discovery:
            advertiser = BonjourAdvertiser(
                name=config.server.name,
                port=config.server.port,
                requires_auth=config.network.require_pairing,
                version=__version__,
                state_path=_discovery_state_path(resolved_database_path),
            )
            try:
                await advertiser.start()
            except Exception:
                LOGGER.warning("Could not start Bonjour advertisement", exc_info=True)
        try:
            yield
        finally:
            if advertiser is not None:
                await advertiser.stop()
            await session_manager.close_all()

    app = FastAPI(
        title=config.server.name,
        version=__version__,
        lifespan=lifespan,
    )
    app.state.browser = browser
    app.state.session_manager = session_manager
    app.state.pairing_manager = pairing_manager
    app.include_router(create_server_router(config, pairing_manager))
    app.include_router(
        create_auth_router(
            database_path=resolved_database_path,
            pairing_manager=pairing_manager,
        )
    )
    app.include_router(
        create_history_router(
            browser,
            resolved_database_path,
            auth_dependency=auth_dependency,
        )
    )
    app.include_router(
        create_sources_router(
            browser,
            auth_dependency=auth_dependency,
        )
    )
    app.include_router(
        create_media_router(
            browser,
            auth_dependency=auth_dependency,
            thumbnail_cache_directory=thumbnail_cache_directory,
            thumbnail_max_dimension=config.cache.thumbnail_max_dimension,
        )
    )
    app.include_router(
        create_playback_router(
            browser,
            session_manager,
            auth_dependency=auth_dependency,
        )
    )
    app.include_router(
        create_subtitle_router(
            browser,
            auth_dependency=auth_dependency,
            cache_directory=subtitle_cache_directory,
        )
    )
    return app


def _discovery_state_path(database_path: str | Path) -> Path | None:
    raw_path = str(database_path)
    if raw_path == ":memory:" or raw_path.startswith("file:"):
        return None
    return Path(raw_path).expanduser().parent / "bonjour_service_name"
