"""Tests for application startup."""

from pathlib import Path

import pytest

from openvideo_server.config import AppConfig
from openvideo_server.main import create_app


@pytest.mark.asyncio
async def test_app_startup_initializes_configured_database(tmp_path: Path) -> None:
    database_path = tmp_path / "database" / "openvideo.db"
    app = create_app(AppConfig(), database_path=database_path)

    async with app.router.lifespan_context(app):
        assert database_path.is_file()
