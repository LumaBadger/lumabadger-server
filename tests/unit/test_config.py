"""Tests for YAML configuration loading."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from lumabadger_server.config import (
    AppConfig,
    ConfigError,
    DownloadConfig,
    LoggingConfig,
    NetworkConfig,
    PairingConfig,
    PlaybackConfig,
    ServerConfig,
    SourceConfig,
    load_config,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Jesses-Mac-mini.local", "Jesses-Mac-mini"),
        ("  Jesses-Mac-mini.local  ", "Jesses-Mac-mini"),
        ("Living Room", "Living Room"),
        ("LumaBadger.Server.local", "LumaBadger"),
    ],
)
def test_server_config_uses_the_name_before_the_first_dot(
    value: str,
    expected: str,
) -> None:
    assert ServerConfig(name=value).name == expected


@pytest.mark.parametrize("value", ["", "   ", ".local", "  .local"])
def test_server_config_rejects_a_blank_name(value: str) -> None:
    with pytest.raises(ValidationError, match="server name cannot be blank"):
        ServerConfig(name=value)


def test_logging_config_defaults_to_info() -> None:
    assert AppConfig().logging.level == "INFO"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("debug", "DEBUG"), ("Info", "INFO"), (" warning ", "WARNING")],
)
def test_logging_config_normalizes_level(value: str, expected: str) -> None:
    assert LoggingConfig(level=value).level == expected


@pytest.mark.parametrize("value", ["verbose", "", "TRACE"])
def test_logging_config_rejects_unknown_levels(value: str) -> None:
    with pytest.raises(ValidationError, match="log level must be one of"):
        LoggingConfig(level=value)


def test_network_config_rejects_removed_pairing_setting() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        NetworkConfig.model_validate({"require_pairing": True})


def test_source_config_rejects_removed_read_only_setting() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SourceConfig.model_validate(
            {
                "id": "films",
                "name": "Films",
                "path": "/media/films",
                "read_only": True,
            }
        )


def test_download_config_defaults() -> None:
    config = AppConfig()

    assert config.download.ttl_hours == 24
    assert config.download.ack_grace_seconds == 900
    assert config.download.conversion_sessions == 2
    assert config.download.disk_buffer_percent == 10
    assert config.download.max_active_jobs_per_device == 2
    assert config.download.queue_depth == 4


@pytest.mark.parametrize(
    "values",
    [
        {"ttl_hours": 0},
        {"ack_grace_seconds": -1},
        {"conversion_sessions": 0},
        {"disk_buffer_percent": 51},
        {"max_active_jobs_per_device": 0},
        {"queue_depth": -1},
    ],
)
def test_download_config_rejects_out_of_range_values(
    values: dict[str, int],
) -> None:
    with pytest.raises(ValidationError):
        DownloadConfig(**values)


def test_pairing_config_defaults() -> None:
    config = AppConfig()

    assert config.pairing.pin_ttl_seconds == 300
    assert config.pairing.pin_max_uses == 1


@pytest.mark.parametrize(
    "values",
    [
        {"pin_ttl_seconds": 29},
        {"pin_ttl_seconds": 2_592_001},
        {"pin_max_uses": 0},
        {"pin_max_uses": 101},
    ],
)
def test_pairing_config_rejects_out_of_range_values(values: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        PairingConfig(**values)


def test_load_config_reads_pairing_section(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "pairing:\n  pin_ttl_seconds: 604800\n  pin_max_uses: 3\n",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert config.pairing.pin_ttl_seconds == 604800
    assert config.pairing.pin_max_uses == 3


def test_playback_transcode_storage_defaults() -> None:
    config = PlaybackConfig()

    assert config.disk_buffer_percent == 10
    assert config.transcode_cache_quota_gb == 20


@pytest.mark.parametrize("value", [-1, 51])
def test_playback_config_rejects_out_of_range_disk_buffer(value: int) -> None:
    with pytest.raises(ValidationError):
        PlaybackConfig(disk_buffer_percent=value)


def test_playback_config_rejects_negative_transcode_quota() -> None:
    with pytest.raises(ValidationError):
        PlaybackConfig(transcode_cache_quota_gb=-1)


def test_load_config_with_defaults_and_source_path_expansion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  name: Test Server\n"
        "network:\n  require_pairing: true\n"
        "sources:\n  - id: films\n    name: Films\n"
        "    path: ~/Movies\n    read_only: false\n",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert config.config_version == 2
    assert config.server.name == "Test Server"
    assert config.server.port == 8080
    assert config.sources[0].path == tmp_path / "Movies"
    values = config.model_dump(mode="json")
    assert "require_pairing" not in values["network"]
    assert "read_only" not in values["sources"][0]
    assert "config_version" not in config_file.read_text(encoding="utf-8")


def test_load_config_migrates_v1_configuration(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "config_version: 1\n"
        "network:\n  require_pairing: true\n"
        "sources:\n  - id: films\n    name: Films\n"
        "    path: /media/films\n    read_only: false\n",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert config.config_version == 2
    assert "require_pairing" not in config.model_dump(mode="json")["network"]
    assert "read_only" not in config.model_dump(mode="json")["sources"][0]


def test_load_config_rejects_false_pairing_during_migration(
    tmp_path: Path,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "config_version: 1\nnetwork:\n  require_pairing: false\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="Pairing is mandatory"):
        load_config(config_file)


@pytest.mark.parametrize(
    ("version", "message"),
    [
        (3, "newer than the supported version"),
        (-1, "Unsupported configuration version"),
        ("one", "must be an integer"),
        (True, "must be an integer"),
    ],
)
def test_load_config_rejects_unsupported_versions(
    tmp_path: Path,
    version: object,
    message: str,
) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(f"config_version: {version!r}\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=message):
        load_config(config_file)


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


def test_network_config_accepts_absolute_advertised_urls() -> None:
    config = NetworkConfig(
        advertised_urls=[
            "https://media.example.com:8443/",
            "http://vpn.example.net/lumabadger/",
        ]
    )

    assert config.advertised_urls == [
        "https://media.example.com:8443",
        "http://vpn.example.net/lumabadger",
    ]


def test_network_config_normalizes_advertised_urls() -> None:
    config = NetworkConfig(
        advertised_urls=["HTTPS://Media.Example.com:443/LumaBadger/"]
    )

    assert config.advertised_urls == ["https://media.example.com/LumaBadger"]


@pytest.mark.parametrize(
    "url",
    [
        "media.example.com:8443",
        "ftp://media.example.com",
        "https://user:secret@media.example.com",
        "https://media.example.com?token=abc",
        "https://media.example.com#fragment",
        "https://:8443",
        "",
    ],
)
def test_network_config_rejects_invalid_advertised_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        NetworkConfig(advertised_urls=[url])


def test_network_config_rejects_duplicate_advertised_urls() -> None:
    with pytest.raises(ValidationError, match="duplicate advertised URL"):
        NetworkConfig(
            advertised_urls=[
                "https://media.example.com:8443",
                "https://MEDIA.example.com:8443/",
            ]
        )


def test_network_config_defaults_to_no_advertised_urls() -> None:
    assert NetworkConfig().advertised_urls == []


@pytest.mark.parametrize("network", ["0.0.0.0/0", "::/0"])
def test_network_config_rejects_catch_all_trusted_proxies(network: str) -> None:
    with pytest.raises(ValidationError, match="cannot cover all addresses"):
        NetworkConfig(trusted_proxies=[network])


def test_network_config_accepts_bounded_trusted_proxies() -> None:
    config = NetworkConfig(
        trusted_proxies=["127.0.0.1", "10.0.0.0/8", "fd00::/8"],
    )

    assert config.trusted_proxies == ["127.0.0.1", "10.0.0.0/8", "fd00::/8"]
