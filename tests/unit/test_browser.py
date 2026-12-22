"""Tests for sandboxed directory browsing."""

import json
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

import lumabadger_server.core.browser as browser_module
from lumabadger_server.config import SourceConfig
from lumabadger_server.core.browser import (
    DEFAULT_BROWSE_LIMIT,
    MAXIMUM_BROWSE_LIMIT,
    Browser,
    EntryKind,
    InvalidIdentifierError,
    PathOutsideSourceError,
    resolve_source_path,
)


def test_browse_source_returns_sorted_entries_with_opaque_ids(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    (source_root / "Zebra.mp4").write_bytes(b"video")
    (source_root / "album").mkdir()
    (source_root / "track.mp3").write_bytes(b"audio")
    (source_root / "notes.txt").write_text("notes", encoding="utf-8")
    outside_file = tmp_path / "outside.mp4"
    outside_file.write_bytes(b"not browsable")
    (source_root / "outside-link.mp4").symlink_to(outside_file)

    browser = Browser([_source(source_root)])
    listing = browser.browse_source("films")

    assert [entry.name for entry in listing.entries] == [
        "album",
        "notes.txt",
        "track.mp3",
        "Zebra.mp4",
    ]
    assert [entry.kind for entry in listing.entries] == [
        EntryKind.DIRECTORY,
        EntryKind.FILE,
        EntryKind.AUDIO,
        EntryKind.VIDEO,
    ]
    assert all(str(source_root) not in entry.id for entry in listing.entries)
    assert browser.get_media_path(listing.entries[-1].id) == source_root / "Zebra.mp4"


def test_pagination_builds_only_the_requested_page(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    for filename in (
        "delta.mp4",
        "Alpha.mp4",
        "charlie.mp3",
        "bravo.txt",
        "echo.mp4",
    ):
        (source_root / filename).write_bytes(b"media")

    resolved_paths: list[str] = []
    real_resolve_source_path = browser_module.resolve_source_path

    def tracking_resolve(
        source_root: str | Path,
        relative_path: str | Path,
    ) -> Path:
        resolved_paths.append(PurePosixPath(relative_path).as_posix())
        return real_resolve_source_path(source_root, relative_path)

    monkeypatch.setattr(browser_module, "resolve_source_path", tracking_resolve)
    browser = Browser([_source(source_root)])

    first_page = browser.browse_source("films", limit=2, offset=1)

    assert [entry.name for entry in first_page.entries] == ["bravo.txt", "charlie.mp3"]
    assert first_page.total_entries == 5
    assert first_page.offset == 1
    assert first_page.limit == 2
    assert first_page.has_more is True
    assert resolved_paths == [".", "bravo.txt", "charlie.mp3"]

    last_page = browser.browse_source("films", limit=2, offset=4)

    assert [entry.name for entry in last_page.entries] == ["echo.mp4"]
    assert last_page.total_entries == 5
    assert last_page.has_more is False
    assert resolved_paths == [".", "bravo.txt", "charlie.mp3", ".", "echo.mp4"]


def test_browse_limit_defaults_and_maximum_are_enforced(tmp_path: Path) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    (source_root / "movie.mp4").write_bytes(b"video")

    browser = Browser([_source(source_root)])

    default_listing = browser.browse_source("films")
    assert default_listing.limit == DEFAULT_BROWSE_LIMIT

    unbounded_listing = browser.browse_source("films", limit=None)
    assert unbounded_listing.limit == DEFAULT_BROWSE_LIMIT

    clamped_listing = browser.browse_source("films", limit=MAXIMUM_BROWSE_LIMIT + 1)
    assert clamped_listing.limit == MAXIMUM_BROWSE_LIMIT


def test_browse_nested_directory_and_ids_are_deterministic(tmp_path: Path) -> None:
    source_root = tmp_path / "media"
    nested = source_root / "Collections" / "Clips"
    nested.mkdir(parents=True)
    (nested / "clip.mov").write_bytes(b"clip")

    first_browser = Browser([_source(source_root)])
    first_root = first_browser.browse_source("films")
    nested_entry = first_root.entries[0]
    collection_listing = first_browser.browse_directory(nested_entry.id)
    clips_entry = collection_listing.entries[0]
    nested_listing = first_browser.browse_directory(clips_entry.id)

    second_browser = Browser([_source(source_root)])
    second_root = second_browser.browse_source("films")

    assert nested_listing.entries[0].name == "clip.mov"
    assert second_root.entries[0].id == nested_entry.id
    assert len(nested_entry.id) == 64


@pytest.mark.parametrize("relative_path", ["../../etc/passwd", "/System"])
def test_resolve_source_path_rejects_traversal(
    tmp_path: Path,
    relative_path: str,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()

    with pytest.raises(PathOutsideSourceError):
        resolve_source_path(source_root, relative_path)


def test_resolve_source_path_rejects_symlink_escape(tmp_path: Path) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    outside_root = tmp_path / "outside"
    outside_root.mkdir()
    (outside_root / "secret.mp4").write_bytes(b"secret")
    (source_root / "external").symlink_to(outside_root)

    with pytest.raises(PathOutsideSourceError):
        resolve_source_path(source_root, "external/secret.mp4")


def test_browser_rejects_unknown_and_non_directory_ids(tmp_path: Path) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    (source_root / "clip.mp4").write_bytes(b"clip")
    browser = Browser([_source(source_root)])
    listing = browser.browse_source("films")
    media_entry = listing.entries[0]

    with pytest.raises(InvalidIdentifierError):
        browser.browse_directory("not-a-valid-id")
    with pytest.raises(InvalidIdentifierError):
        browser.browse_directory(media_entry.id)


@pytest.mark.parametrize(
    "filename",
    [
        "track.aac",
        "track.aiff",
        "track.caf",
        "track.m4a",
        "track.mp3",
        "track.opus",
        "track.wav",
    ],
)
def test_native_audio_formats_are_classified_as_audio(
    tmp_path: Path,
    filename: str,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    (source_root / filename).write_bytes(b"audio")

    listing = Browser([_source(source_root)]).browse_source("films")

    assert listing.entries[0].kind == EntryKind.AUDIO


def test_flv_files_are_classified_as_video(tmp_path: Path) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    (source_root / "clip.flv").write_bytes(b"video")

    listing = Browser([_source(source_root)]).browse_source("films")

    assert listing.entries[0].kind == EntryKind.VIDEO


def test_identifier_registration_waits_for_persistence_snapshot(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "media"
    source_root.mkdir()
    browser = Browser(
        [_source(source_root)],
        identifier_store_path=tmp_path / "identifiers.json",
    )
    started = threading.Event()
    allow_snapshot = threading.Event()
    writer_done = threading.Event()
    errors: list[BaseException] = []

    class SlowIdentifierDict(dict[str, tuple[str, PurePosixPath, bool]]):
        def items(self) -> Any:
            started.set()
            assert allow_snapshot.wait(timeout=2)
            return super().items()

    browser._identifiers = SlowIdentifierDict(browser._identifiers)
    browser._store_dirty = True

    def persist() -> None:
        try:
            browser._persist_identifier_store()
        except BaseException as exc:
            errors.append(exc)

    def register() -> None:
        try:
            browser._register_identifier(
                "films",
                PurePosixPath("new.mp4"),
                is_directory=False,
            )
        except BaseException as exc:
            errors.append(exc)
        finally:
            writer_done.set()

    persist_thread = threading.Thread(target=persist)
    persist_thread.start()
    assert started.wait(timeout=2)
    writer_thread = threading.Thread(target=register)
    writer_thread.start()
    time.sleep(0.1)
    assert writer_done.is_set() is False
    allow_snapshot.set()
    persist_thread.join(timeout=2)
    writer_thread.join(timeout=2)

    assert not errors
    browser._persist_identifier_store()
    payload = json.loads((tmp_path / "identifiers.json").read_text())
    assert any(
        record["path"] == "new.mp4" for record in payload["identifiers"].values()
    )


def _source(path: Path) -> SourceConfig:
    return SourceConfig(id="films", name="Films", path=path)
