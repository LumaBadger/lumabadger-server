"""Tests for macOS privacy (TCC) denial handling."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi import FastAPI
from support import authed_client_for

from lumabadger_server.config import AppConfig, NetworkConfig, SourceConfig
from lumabadger_server.core.browser import Browser, SourcePermissionError
from lumabadger_server.macos import tcc
from lumabadger_server.main import create_app


def _source(path: Path) -> SourceConfig:
    return SourceConfig(id="films", name="Films", path=path)


def _deny(monkeypatch: pytest.MonkeyPatch, target: Path, method: str) -> None:
    """Make one path method raise the macOS permission error."""
    original = getattr(Path, method)

    def guarded(self: Path) -> bool:
        if self == target:
            raise PermissionError(13, "Operation not permitted")
        return bool(original(self))

    monkeypatch.setattr(Path, method, guarded)


@pytest.mark.parametrize(
    ("relative_path", "expected"),
    [
        ("Desktop/clip.mp4", "Desktop"),
        ("Documents/clip.mp4", "Documents"),
        ("Downloads/clip.mp4", "Downloads"),
        (
            "Pictures/Photos Library.photoslibrary/originals/clip.mp4",
            "the Photos library",
        ),
        ("Movies/clip.mp4", None),
    ],
)
def test_protected_area_label_recognizes_guarded_locations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relative_path: str,
    expected: str | None,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    assert tcc.protected_area_label(tmp_path / relative_path) == expected


def test_permission_denial_message_names_binary_and_full_disk_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    denied_path = tmp_path / "Documents" / "clip.mp4"

    message = tcc.describe_permission_denial(
        denied_path,
        binary_path="/usr/local/bin/lumabadger-server",
    )

    assert "/usr/local/bin/lumabadger-server" in message
    assert "Full Disk Access" in message
    assert "Documents" in message
    assert str(denied_path) not in message


def test_permission_denial_message_covers_photos_library(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    library = tmp_path / "Pictures" / "Photos Library.photoslibrary"

    message = tcc.describe_permission_denial(library, binary_path="/bin/lumabadger")

    assert "Photos library" in message
    assert "Full Disk Access" in message


def test_browse_source_reports_permission_denials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    browser = Browser([_source(source_root)])
    _deny(monkeypatch, source_root, "is_dir")

    with pytest.raises(SourcePermissionError):
        browser.browse_source("films")


def test_get_media_path_reports_permission_denials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    media_file = source_root / "clip.mp4"
    media_file.write_bytes(b"video")
    browser = Browser([_source(source_root)])
    media_id = browser.browse_source("films").entries[0].id
    _deny(monkeypatch, media_file, "is_file")

    with pytest.raises(SourcePermissionError):
        browser.get_media_path(media_id)


@pytest.mark.asyncio
async def test_browse_route_returns_403_with_full_disk_access_guidance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    _deny(monkeypatch, source_path, "is_dir")

    async with _client_for(app) as client:
        response = await client.get("/api/v1/sources/films/browse")

    assert response.status_code == 403
    assert "Full Disk Access" in response.text
    assert str(source_path) not in response.text


@pytest.mark.asyncio
async def test_media_route_returns_403_when_the_file_is_denied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_path = tmp_path / "media"
    source_path.mkdir()
    media_file = source_path / "clip.mp4"
    media_file.write_bytes(b"video")
    app = create_app(
        AppConfig(
            network=NetworkConfig(),
            sources=[SourceConfig(id="films", name="Films", path=source_path)],
        ),
        database_path=tmp_path / "database.db",
    )
    media_id = app.state.browser.browse_source("films").entries[0].id
    _deny(monkeypatch, media_file, "is_file")

    async with _client_for(app) as client:
        response = await client.get(f"/api/v1/media/{media_id}")

    assert response.status_code == 403
    assert "Full Disk Access" in response.text
    assert str(media_file) not in response.text


@asynccontextmanager
async def _client_for(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    async with authed_client_for(app) as client:
        yield client
