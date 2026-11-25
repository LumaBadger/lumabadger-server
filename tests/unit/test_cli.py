"""Tests for the command-line entry point."""

from pathlib import Path

import click.testing
import pytest
from fastapi import FastAPI

from openvideo_server import cli


def test_main_loads_config_and_starts_uvicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: CLI Test\n  port: 8123\n  bind_address: 127.0.0.1\n",
        encoding="utf-8",
    )
    run_arguments: dict[str, object] = {}

    def fake_run(app: FastAPI, *, host: str, port: int) -> None:
        run_arguments.update(app=app, host=host, port=port)

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)

    result = click.testing.CliRunner().invoke(
        cli.main,
        ["--config", str(config_file)],
    )

    assert result.exit_code == 0, result.output
    assert run_arguments["host"] == "127.0.0.1"
    assert run_arguments["port"] == 8123
    app = run_arguments["app"]
    assert isinstance(app, FastAPI)
    assert app.title == "CLI Test"


def test_main_reports_missing_default_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cli.runtime,
        "default_config_path",
        lambda: tmp_path / "config.yaml",
    )

    result = click.testing.CliRunner().invoke(cli.main)

    assert result.exit_code == 1
    assert "setup" in result.output


def test_server_command_is_named_server_with_a_hidden_alias() -> None:
    commands = cli.main.commands

    assert "server" in commands
    assert commands["serve"].hidden is True
