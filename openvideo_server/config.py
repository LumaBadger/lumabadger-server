"""Application configuration models and YAML loading."""

from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ConfigError(ValueError):
    """Raised when a configuration file cannot be parsed."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerConfig(StrictModel):
    name: str = "OpenVideo Server"
    port: int = Field(default=8080, ge=1, le=65535)
    bind_address: str = "0.0.0.0"


class NetworkConfig(StrictModel):
    local_discovery: bool = True
    remote_access_enabled: bool = True
    require_pairing: bool = True


class PlaybackConfig(StrictModel):
    max_simultaneous_transcodes: int = Field(default=2, ge=1)
    hardware_acceleration: bool = True
    preferred_video_codec: str = "h264"
    preferred_audio_codec: str = "aac"


class SourceConfig(StrictModel):
    id: str
    name: str
    path: Path
    enabled: bool = True
    read_only: bool = True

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


class AppConfig(StrictModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    playback: PlaybackConfig = Field(default_factory=PlaybackConfig)
    sources: list[SourceConfig] = Field(default_factory=list)
    cache: CacheConfig = Field(default_factory=CacheConfig)

    @model_validator(mode="after")
    def source_ids_are_unique(self) -> Self:
        source_ids = [source.id for source in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("source ids must be unique")
        return self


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
    return AppConfig.model_validate(data)
