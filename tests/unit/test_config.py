"""Tests for YAML configuration loading."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from openvideo_server.config import AppConfig, ConfigError, load_config


def test_load_config_with_defaults_and_source_path_expansion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: Test Server\nsources:\n"
        "  - id: films\n    name: Films\n    path: ~/Movies\n",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert config.server.name == "Test Server"
    assert config.server.port == 8080
    assert config.sources[0].path == tmp_path / "Movies"


def test_load_config_rejects_non_absolute_source_path(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "sources:\n  - id: films\n    name: Films\n    path: Movies\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError, match="source path must be absolute"):
        load_config(config_file)


def test_load_config_rejects_duplicate_source_ids() -> None:
    with pytest.raises(ValidationError, match="source ids must be unique"):
        AppConfig.model_validate(
            {
                "sources": [
                    {"id": "films", "name": "Films", "path": "/media/films"},
                    {"id": "films", "name": "Other Films", "path": "/media/other"},
                ]
            }
        )


def test_load_config_reports_invalid_yaml(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text("server: [", encoding="utf-8")

    with pytest.raises(ConfigError, match="Invalid YAML"):
        load_config(config_file)
