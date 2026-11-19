"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from openvideo_server.api.routes_media import create_media_router
from openvideo_server.config import AppConfig
from openvideo_server.core.browser import Browser
from openvideo_server.storage.db import default_database_path, initialize_database


def create_app(
    config: AppConfig,
    database_path: str | Path | None = None,
) -> FastAPI:
    """Create the API application and initialize storage at startup."""
    resolved_database_path = (
        default_database_path() if database_path is None else database_path
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        await initialize_database(resolved_database_path)
        yield

    app = FastAPI(
        title=config.server.name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.browser = Browser(config.sources)
    app.include_router(
        create_media_router(
            app.state.browser,
            require_pairing=config.network.require_pairing,
        )
    )
    return app
