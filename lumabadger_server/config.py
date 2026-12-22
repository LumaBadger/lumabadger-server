"""Application configuration models and YAML loading."""

import ipaddress
import json
import os
import re
import shutil
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

from lumabadger_server import runtime

_CURRENT_CONFIG_VERSION = 2
_BOOLEAN_ADAPTER = TypeAdapter(bool)


class ConfigError(ValueError):
    """Raised when a configuration file cannot be parsed."""


_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_server_name(value: str) -> str:
    """Return the server name before the first dot."""
    candidate = value.split(".", 1)[0].strip()
    if not candidate:
        raise ValueError("server name cannot be blank")
    return candidate


def _normalize_advertised_url(value: str) -> str:
    """Validate an advertised URL and return its normalized form."""
    candidate = value.strip()
    if not candidate:
        raise ValueError("advertised URL cannot be blank")
    try:
        parsed = urlsplit(candidate)
    except ValueError as exc:
        raise ValueError(f"invalid advertised URL: {value}") from exc
    scheme = parsed.scheme.casefold()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError(f"advertised URL must use http or https: {value}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"advertised URL must not contain credentials: {value}")
    if parsed.query or parsed.fragment:
        raise ValueError(
            f"advertised URL must not contain a query or fragment: {value}"
        )
    host = parsed.hostname
    if not host:
        raise ValueError(f"advertised URL must include a host: {value}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"advertised URL has an invalid port: {value}") from exc
    host_part = f"[{host}]" if ":" in host else host
    netloc = (
        host_part if port in (None, _DEFAULT_PORTS[scheme]) else (f"{host_part}:{port}")
    )
    path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{path}"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerConfig(StrictModel):
    name: str = "LumaBadger Server"
    port: int = Field(default=8080, ge=1, le=65535)
    bind_address: str = "0.0.0.0"

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return normalize_server_name(value)


class NetworkConfig(StrictModel):
    local_discovery: bool = True
    remote_access_enabled: bool = True
    trusted_proxies: list[str] = Field(default_factory=list)
    advertised_urls: list[str] = Field(default_factory=list)

    @field_validator("trusted_proxies")
    @classmethod
    def validate_trusted_proxies(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            candidate = value.strip()
            if not candidate:
                raise ValueError("trusted proxy addresses cannot be blank")
            try:
                network = ipaddress.ip_network(candidate, strict=False)
            except ValueError as exc:
                raise ValueError(f"invalid trusted proxy address: {candidate}") from exc
            if network.prefixlen == 0:
                raise ValueError(
                    f"trusted proxy address cannot cover all addresses: {candidate}"
                )
            normalized.append(candidate)
        return normalized

    @field_validator("advertised_urls")
    @classmethod
    def validate_advertised_urls(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            url = _normalize_advertised_url(value)
            if url in normalized:
                raise ValueError(f"duplicate advertised URL: {url}")
            normalized.append(url)
        return normalized


class PairingConfig(StrictModel):
    pin_ttl_seconds: int = Field(default=300, ge=30, le=2592000)
    pin_max_uses: int = Field(default=1, ge=1, le=100)


class PlaybackConfig(StrictModel):
    max_simultaneous_transcodes: int = Field(default=2, ge=1)
    hardware_acceleration: bool = True
    preferred_video_codec: str = "h264"
    preferred_audio_codec: str = "aac"
    session_idle_timeout_seconds: int = Field(default=300, ge=30)
    hls_segment_seconds: int = Field(default=4, ge=1, le=30)
    disk_buffer_percent: int = Field(default=10, ge=0, le=50)
    transcode_cache_quota_gb: int = Field(default=20, ge=0)


class SourceConfig(StrictModel):
    id: str
    name: str
    path: Path
    enabled: bool = True

    @field_validator("path", mode="before")
    @classmethod
    def expand_source_path(cls, value: str | Path) -> Path:
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise ValueError("source path must be absolute")
        return path


class CacheConfig(StrictModel):
    thumbnail_max_dimension: int = Field(default=480, ge=1)
    cache_retention_days: int = Field(default=30, ge=0)


class DownloadConfig(StrictModel):
    ttl_hours: int = Field(default=24, ge=1)
    ack_grace_seconds: int = Field(default=900, ge=0)
    conversion_sessions: int = Field(default=2, ge=1)
    disk_buffer_percent: int = Field(default=10, ge=0, le=50)
    max_active_jobs_per_device: int = Field(default=2, ge=1)
    queue_depth: int = Field(default=4, ge=0)


_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class LoggingConfig(StrictModel):
    level: str = "INFO"

    @field_validator("level")
    @classmethod
    def validate_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _LOG_LEVELS:
            raise ValueError(
                f"log level must be one of {', '.join(sorted(_LOG_LEVELS))}"
            )
        return normalized


class BinaryConfig(StrictModel):
    ffmpeg: str | None = None
    ffprobe: str | None = None


class AppConfig(StrictModel):
    config_version: Literal[2] = 2
    server: ServerConfig = Field(default_factory=ServerConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    pairing: PairingConfig = Field(default_factory=PairingConfig)
    playback: PlaybackConfig = Field(default_factory=PlaybackConfig)
    sources: list[SourceConfig] = Field(default_factory=list)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    download: DownloadConfig = Field(default_factory=DownloadConfig)
    binaries: BinaryConfig = Field(default_factory=BinaryConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

    @model_validator(mode="after")
    def source_ids_are_unique(self) -> Self:
        source_ids = [source.id for source in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("source ids must be unique")
        return self


def _migrate_config_v1_to_v2(data: dict[str, object]) -> dict[str, object]:
    """Remove settings that no longer describe supported server behavior."""
    migrated = dict(data)
    network_value = migrated.get("network")
    if isinstance(network_value, dict):
        network = dict(network_value)
        if "require_pairing" in network:
            require_pairing = _BOOLEAN_ADAPTER.validate_python(
                network["require_pairing"]
            )
            if not require_pairing:
                raise ConfigError(
                    "Pairing is mandatory; remove the invalid "
                    "network.require_pairing: false setting"
                )
            network.pop("require_pairing")
        migrated["network"] = network

    sources_value = migrated.get("sources")
    if isinstance(sources_value, list):
        sources: list[object] = []
        for source_value in sources_value:
            if isinstance(source_value, dict):
                source = dict(source_value)
                if "read_only" in source:
                    _BOOLEAN_ADAPTER.validate_python(source["read_only"])
                    source.pop("read_only")
                sources.append(source)
            else:
                sources.append(source_value)
        migrated["sources"] = sources
    migrated["config_version"] = 2
    return migrated


def _migrate_config(data: dict[str, object]) -> dict[str, object]:
    """Migrate a parsed configuration mapping to the current schema version."""
    version = data.get("config_version", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigError("Configuration version must be an integer")
    if version < 0:
        raise ConfigError(f"Unsupported configuration version: {version}")
    if version > _CURRENT_CONFIG_VERSION:
        raise ConfigError(
            f"Configuration version {version} is newer than the supported "
            f"version {_CURRENT_CONFIG_VERSION}"
        )

    migrated = dict(data)
    while version < _CURRENT_CONFIG_VERSION:
        if version == 0:
            migrated["config_version"] = 1
        elif version == 1:
            migrated = _migrate_config_v1_to_v2(migrated)
        else:
            raise ConfigError(f"No migration is available from version {version}")
        version += 1
    return migrated


def source_id_from_name(name: str) -> str:
    """Derive a stable source id from a folder name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "source"


def write_config(config_path: Path, config: AppConfig) -> None:
    """Write the configuration file, keeping a `.bak` copy of the previous one."""
    runtime.ensure_directory(config_path.parent)
    if config_path.is_file():
        shutil.copy2(config_path, config_path.with_name(f"{config_path.name}.bak"))
    payload = yaml.safe_dump(
        json.loads(config.model_dump_json(exclude_none=True)), sort_keys=False
    )
    temporary = config_path.with_name(f"{config_path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, config_path)


def load_config(config_path: str | Path) -> AppConfig:
    """Load and validate a YAML configuration file."""
    path = Path(config_path).expanduser()
    try:
        with path.open(encoding="utf-8") as config_file:
            data = yaml.safe_load(config_file)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in configuration file: {path}") from exc

    if not isinstance(data, dict):
        raise ConfigError("Configuration file must contain a YAML mapping")
    return AppConfig.model_validate(_migrate_config(data))
