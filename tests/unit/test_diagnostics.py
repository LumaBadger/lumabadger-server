"""Tests for the diagnostics behind `status --doctor`."""

import sqlite3
from pathlib import Path

import pytest

from lumabadger_server import diagnostics
from lumabadger_server.config import AppConfig
from lumabadger_server.media import binaries


def test_human_size_formats_bytes_kilobytes_and_megabytes() -> None:
    assert diagnostics.human_size(512) == "512 B"
    assert diagnostics.human_size(2048) == "2.0 KB"
    assert diagnostics.human_size(5 * 1024 * 1024) == "5.0 MB"


def test_probe_source_reports_a_readable_directory(tmp_path: Path) -> None:
    folder = tmp_path / "Films"
    folder.mkdir()

    assert diagnostics.probe_source(folder) == diagnostics.SOURCE_READABLE


def test_probe_source_reports_a_missing_directory(tmp_path: Path) -> None:
    assert diagnostics.probe_source(tmp_path / "Nope") == diagnostics.SOURCE_MISSING


def test_probe_source_reports_a_file(tmp_path: Path) -> None:
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")

    assert diagnostics.probe_source(media) == diagnostics.SOURCE_NOT_A_DIRECTORY


def test_probe_source_reports_permission_denied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "Private"
    folder.mkdir()

    def denied(self: Path) -> object:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "iterdir", denied)

    assert diagnostics.probe_source(folder) == diagnostics.SOURCE_PERMISSION_DENIED


def test_database_integrity_reports_a_missing_database(tmp_path: Path) -> None:
    assert diagnostics.database_integrity(tmp_path / "lumabadger.db") == "missing"


def test_database_integrity_reports_ok_for_a_healthy_database(tmp_path: Path) -> None:
    database_path = tmp_path / "lumabadger.db"
    connection = sqlite3.connect(database_path)
    connection.execute("CREATE TABLE example (id INTEGER PRIMARY KEY)")
    connection.commit()
    connection.close()

    assert diagnostics.database_integrity(database_path) == "ok"


def test_directory_size_adds_up_the_files(tmp_path: Path) -> None:
    (tmp_path / "a.bin").write_bytes(b"x" * 10)
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "b.bin").write_bytes(b"y" * 5)

    assert diagnostics.directory_size(tmp_path) == 15


def test_build_report_covers_every_section(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(diagnostics, "launch_agent_pid", lambda: 4321)
    monkeypatch.setattr(
        diagnostics,
        "FFmpegManager",
        lambda: _StubManager(tmp_path),
    )
    source = tmp_path / "Films"
    source.mkdir()
    config = AppConfig.model_validate(
        {"sources": [{"id": "films", "name": "Films", "path": str(source)}]}
    )

    sections = diagnostics.build_report(
        config_path=tmp_path / "config.yaml",
        config=config,
        capability_version=6,
        reachable=True,
    )

    titles = [section.title for section in sections]
    assert titles == [
        "Server",
        "Configuration",
        "Media binaries",
        "Database",
        "media_identifiers.json",
        "Storage",
        "Admin socket",
        "LaunchAgent",
        "Sources",
    ]

    configuration = next(
        section for section in sections if section.title == "Configuration"
    )
    assert "State: valid" in configuration.lines
    assert "Sources: 1" in configuration.lines

    sources = next(section for section in sections if section.title == "Sources")
    assert "Source 1" in sources.lines
    report = diagnostics.format_report(sections)
    assert "Films" not in report
    assert "films" not in report
    assert str(tmp_path) not in report
    assert "  Read: readable" in sources.lines

    launch_agent = next(
        section for section in sections if section.title == "LaunchAgent"
    )
    assert "PID: 4321" in launch_agent.lines

    server = next(section for section in sections if section.title == "Server")
    assert "Capability version: 6" in server.lines


def test_build_report_describes_a_missing_configuration(tmp_path: Path) -> None:
    sections = diagnostics.build_report(
        config_path=tmp_path / "config.yaml",
        config=None,
    )

    configuration = next(
        section for section in sections if section.title == "Configuration"
    )
    assert "State: missing" in configuration.lines

    sources = next(section for section in sections if section.title == "Sources")
    assert "No sources configured." in sources.lines


def test_build_report_notes_a_platform_without_a_managed_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(diagnostics, "launch_agent_pid", lambda: None)
    monkeypatch.setattr(
        diagnostics,
        "FFmpegManager",
        lambda: _StubManager(tmp_path),
    )
    monkeypatch.setattr(binaries.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(binaries.platform, "system", lambda: "Linux")

    sections = diagnostics.build_report(
        config_path=tmp_path / "config.yaml",
        config=AppConfig(),
    )

    media = next(section for section in sections if section.title == "Media binaries")
    assert any("Managed binaries: unavailable" in line for line in media.lines)


def test_format_report_wraps_the_sections_in_a_fenced_block(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(diagnostics, "launch_agent_pid", lambda: None)
    monkeypatch.setattr(
        diagnostics,
        "FFmpegManager",
        lambda: _StubManager(tmp_path),
    )

    report = diagnostics.format_report(
        diagnostics.build_report(
            config_path=tmp_path / "config.yaml",
            config=AppConfig(),
        )
    )

    assert report.startswith("```text\n")
    assert report.endswith("\n```")
    assert "== Configuration ==" in report


class _StubManager:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def status(self) -> binaries.BinaryStatus:
        return binaries.BinaryStatus(
            version="9.1",
            architecture="arm64",
            directory=self._directory,
            ffmpeg_path=self._directory / "ffmpeg",
            ffprobe_path=self._directory / "ffprobe",
            ffmpeg_installed=True,
            ffprobe_installed=True,
        )


def test_identifier_store_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LUMABADGER_HOME", str(tmp_path))
    store = diagnostics.runtime.identifier_store_path()
    assert diagnostics._identifier_store_lines() == ["State: missing"]
    store.parent.mkdir()
    store.write_text("{")
    assert diagnostics._identifier_store_lines() == ["Size: 1 B", "State: invalid JSON"]
    store.write_text('{"identifiers":[]}')
    assert "State: invalid format" in diagnostics._identifier_store_lines()
    store.unlink()
    store.mkdir()
    assert diagnostics._identifier_store_lines() == ["State: unreadable"]
