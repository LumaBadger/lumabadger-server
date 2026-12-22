"""Tests for application startup."""

from pathlib import Path

import pytest

from lumabadger_server.config import AppConfig, SourceConfig
from lumabadger_server.core.browser import Browser
from lumabadger_server.main import create_app


@pytest.mark.asyncio
async def test_app_startup_initializes_configured_database(tmp_path: Path) -> None:
    database_path = tmp_path / "database" / "lumabadger.db"
    app = create_app(AppConfig(), database_path=database_path)

    async with app.router.lifespan_context(app):
        assert database_path.is_file()
        assert isinstance(app.state.browser, Browser)


def test_app_browser_uses_configured_sources(tmp_path: Path) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    (source_path / "clip.mp4").write_bytes(b"clip")
    config = AppConfig(
        sources=[SourceConfig(id="films", name="Films", path=source_path)]
    )

    app = create_app(config, database_path=tmp_path / "lumabadger.db")
    listing = app.state.browser.browse_source("films")

    assert [entry.name for entry in listing.entries] == ["clip.mp4"]
