"""Tests for the interactive basic setup wizard."""

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from lumabadger_server import setup_wizard
from lumabadger_server.config import AppConfig, load_config


def _write_config(path: Path) -> Path:
    config = AppConfig()
    path.write_text(
        config.model_dump_json(exclude_none=True),
        encoding="utf-8",
    )
    return path


def test_default_server_name_uses_the_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(setup_wizard.socket, "gethostname", lambda: "Living-Room-Mac")

    assert setup_wizard.default_server_name() == "Living-Room-Mac"


def test_default_server_name_drops_the_hostname_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        setup_wizard.socket, "gethostname", lambda: "Jesses-Mac-mini.local"
    )

    assert setup_wizard.default_server_name() == "Jesses-Mac-mini"


def test_default_server_name_falls_back_when_the_hostname_is_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(setup_wizard.socket, "gethostname", lambda: "   ")

    assert setup_wizard.default_server_name() == "LumaBadger Server"


def test_unescape_dragged_path_handles_escaped_spaces_and_quotes() -> None:
    assert (
        setup_wizard.unescape_dragged_path("/Users/me/My\\ Movies")
        == "/Users/me/My Movies"
    )
    assert (
        setup_wizard.unescape_dragged_path('"/Users/me/My Movies"')
        == "/Users/me/My Movies"
    )


def test_resolve_media_folder_accepts_an_existing_directory(tmp_path: Path) -> None:
    folder = tmp_path / "Films"
    folder.mkdir()

    assert setup_wizard.resolve_media_folder(str(folder)) == folder


def test_resolve_media_folder_rejects_a_missing_directory(tmp_path: Path) -> None:
    missing = tmp_path / "Nope"

    with pytest.raises(ValueError, match="does not exist"):
        setup_wizard.resolve_media_folder(str(missing))


def test_resolve_media_folder_rejects_a_file(tmp_path: Path) -> None:
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")

    with pytest.raises(ValueError, match="not a directory"):
        setup_wizard.resolve_media_folder(str(media))


def test_resolve_media_folder_rejects_a_relative_path() -> None:
    with pytest.raises(ValueError, match="absolute"):
        setup_wizard.resolve_media_folder("relative/films")


def test_resolve_media_folder_rejects_parent_directory_segments(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\.\."):
        setup_wizard.resolve_media_folder(str(tmp_path / ".." / "films"))


def test_apply_basic_settings_updates_the_server_and_network(tmp_path: Path) -> None:
    config = AppConfig()

    updated = setup_wizard.apply_basic_settings(
        config,
        setup_wizard.BasicSettings(
            server_name="Living Room",
            bind_address="127.0.0.1",
            port=9000,
            local_discovery=False,
            media_folders=(),
        ),
    )

    assert updated.server.name == "Living Room"
    assert updated.server.bind_address == "127.0.0.1"
    assert updated.server.port == 9000
    assert updated.network.local_discovery is False
    assert updated.sources == []


def test_apply_basic_settings_adds_the_media_source(tmp_path: Path) -> None:
    folder = tmp_path / "My Movies"
    folder.mkdir()

    updated = setup_wizard.apply_basic_settings(
        AppConfig(),
        setup_wizard.BasicSettings(
            server_name="LumaBadger",
            bind_address="0.0.0.0",
            port=8080,
            local_discovery=True,
            media_folders=(folder,),
        ),
    )

    assert len(updated.sources) == 1
    source = updated.sources[0]
    assert source.id == "my-movies"
    assert source.name == "My Movies"
    assert source.path == folder
    assert source.enabled is True


def test_apply_basic_settings_keeps_source_ids_unique(tmp_path: Path) -> None:
    folder = tmp_path / "Films"
    folder.mkdir()
    config = AppConfig.model_validate(
        {
            "sources": [
                {"id": "films", "name": "Films", "path": str(folder)},
            ]
        }
    )

    updated = setup_wizard.apply_basic_settings(
        config,
        setup_wizard.BasicSettings(
            server_name="LumaBadger",
            bind_address="0.0.0.0",
            port=8080,
            local_discovery=True,
            media_folders=(folder,),
        ),
    )

    assert [source.id for source in updated.sources] == ["films", "films-2"]


def test_offer_basic_setup_skips_when_the_terminal_is_not_interactive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = _write_config(tmp_path / "config.yaml")
    monkeypatch.setattr(
        setup_wizard, "stdin_is_interactive", lambda: False, raising=True
    )

    assert setup_wizard.offer_basic_setup(config_path) is False
    assert load_config(config_path).server.name == "LumaBadger Server"


def test_offer_basic_setup_declines_when_the_user_says_no(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = _write_config(tmp_path / "config.yaml")
    monkeypatch.setattr(
        setup_wizard, "stdin_is_interactive", lambda: True, raising=True
    )

    @click.command()
    def wizard() -> None:
        setup_wizard.offer_basic_setup(config_path)

    result = CliRunner().invoke(wizard, input="n\n")

    assert result.exit_code == 0
    assert "Would you like me to help you configure some basic settings?" in (
        result.output
    )
    assert load_config(config_path).server.name == "LumaBadger Server"


def test_offer_basic_setup_writes_the_answers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = _write_config(tmp_path / "config.yaml")
    folder = tmp_path / "Films"
    folder.mkdir()
    monkeypatch.setattr(
        setup_wizard, "stdin_is_interactive", lambda: True, raising=True
    )
    monkeypatch.setattr(
        setup_wizard.socket, "gethostname", lambda: "Living-Room-Mac.local"
    )

    @click.command()
    def wizard() -> None:
        setup_wizard.offer_basic_setup(config_path)

    result = CliRunner().invoke(
        wizard,
        input=(f"y\nLiving Room.local\n127.0.0.1\n9000\nn\n{folder}\n\n"),
    )

    assert result.exit_code == 0, result.output
    assert "Server name [Living-Room-Mac]" in result.output
    assert "Advertise on the local network?" in result.output

    config = load_config(config_path)
    assert config.server.name == "Living Room"
    assert config.server.bind_address == "127.0.0.1"
    assert config.server.port == 9000
    assert config.network.local_discovery is False
    assert [source.path for source in config.sources] == [folder]


def test_offer_basic_setup_rejects_an_invalid_media_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = _write_config(tmp_path / "config.yaml")
    monkeypatch.setattr(
        setup_wizard, "stdin_is_interactive", lambda: True, raising=True
    )

    @click.command()
    def wizard() -> None:
        setup_wizard.offer_basic_setup(config_path)

    result = CliRunner().invoke(
        wizard,
        input=("y\n\n\n\n\n" + f"{tmp_path / 'missing'}\n\n"),
    )

    assert result.exit_code == 0, result.output
    assert "media folder does not exist" in result.output
    assert load_config(config_path).sources == []


def test_setup_collects_distinct_readable_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = _write_config(tmp_path / "config.yaml")
    folders = [tmp_path / disk / "Films" for disk in ("A", "B")]
    for folder in folders:
        folder.mkdir(parents=True)
    monkeypatch.setattr(setup_wizard, "stdin_is_interactive", lambda: True)

    @click.command()
    def wizard() -> None:
        setup_wizard.offer_basic_setup(config_path)

    result = CliRunner().invoke(
        wizard, input=f"y\n\n\n\n\n{folders[0]}\n{folders[0]}\n{folders[1]}\n\n"
    )
    assert result.exit_code == 0, result.output
    assert "already configured" in result.output
    sources = load_config(config_path).sources
    assert [source.path for source in sources] == folders
    assert sources[0].id != sources[1].id


def test_setup_rejects_unreadable_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        setup_wizard.diagnostics, "probe_source", lambda path: "permission denied"
    )
    with pytest.raises(ValueError, match="permission denied"):
        setup_wizard.resolve_media_folder(str(tmp_path))
