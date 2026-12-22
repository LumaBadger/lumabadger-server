"""Tests for runtime filesystem locations."""

from pathlib import Path

import pytest

from lumabadger_server import runtime


def test_application_support_directory_honors_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(runtime.HOME_ENVIRONMENT_VARIABLE, str(tmp_path))

    assert runtime.application_support_directory() == tmp_path
    assert runtime.default_config_path() == tmp_path / "config" / "config.yaml"
    assert runtime.binary_directory() == tmp_path / "bin"
    assert runtime.admin_socket_path() == tmp_path / "admin.sock"
    assert (
        runtime.identifier_store_path()
        == tmp_path / "database" / "media_identifiers.json"
    )
    assert runtime.server_pid_path() == tmp_path / "server.pid"


def test_application_support_directory_defaults_to_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(runtime.HOME_ENVIRONMENT_VARIABLE, raising=False)

    expected = Path.home() / "Library" / "Application Support" / "LumaBadger"
    assert runtime.application_support_directory() == expected


def test_ensure_directory_creates_nested_paths(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b"

    assert runtime.ensure_directory(target) == target
    assert target.is_dir()
