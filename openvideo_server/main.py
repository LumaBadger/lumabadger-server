"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from openvideo_server.api.routes_history import create_history_router
from openvideo_server.api.routes_media import create_media_router
from openvideo_server.api.routes_playback import create_playback_router
from openvideo_server.api.routes_server import create_server_router
from openvideo_server.api.routes_sources import create_sources_router
from openvideo_server.api.routes_subtitles import create_subtitle_router
from openvideo_server.config import AppConfig
from openvideo_server.core.browser import Browser
from openvideo_server.core.session_manager import HlsSessionManager
from openvideo_server.storage.db import default_database_path, initialize_database


def create_app(
    config: AppConfig,
    database_path: str | Path | None = None,
    transcode_root: str | Path | None = None,
    subtitle_cache_directory: str | Path | None = None,
    thumbnail_cache_directory: str | Path | None = None,
) -> FastAPI:
    """Create the API application and initialize storage at startup."""
    resolved_database_path = (
        default_database_path() if database_path is None else database_path
    )
    browser = Browser(config.sources)
    session_manager = HlsSessionManager(config.playback, transcode_root)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        await initialize_database(resolved_database_path)
        try:
            yield
        finally:
            await session_manager.close_all()

    app = FastAPI(
        title=config.server.name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.browser = browser
    app.state.session_manager = session_manager
    app.include_router(create_server_router(config))
    app.include_router(
        create_history_router(
            browser,
            resolved_database_path,
            require_pairing=config.network.require_pairing,
        )
    )
    app.include_router(
        create_sources_router(
            browser,
            require_pairing=config.network.require_pairing,
        )
    )
    app.include_router(
        create_media_router(
            browser,
            require_pairing=config.network.require_pairing,
            thumbnail_cache_directory=thumbnail_cache_directory,
            thumbnail_max_dimension=config.cache.thumbnail_max_dimension,
        )
    )
    app.include_router(
        create_playback_router(
            browser,
            session_manager,
            require_pairing=config.network.require_pairing,
        )
    )
    app.include_router(
        create_subtitle_router(
            browser,
            require_pairing=config.network.require_pairing,
            cache_directory=subtitle_cache_directory,
        )
    )
    return app
