"""Client media capability models shared by playback and download routes."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ClientCapabilities(BaseModel):
    """Codecs and containers a client can play without server conversion.

    The server strips surrounding whitespace, casefolds each value, removes
    leading dots, and collapses duplicates. Send lowercase values without a
    leading dot. A value that is empty after trimming is rejected with `422`.
    """

    model_config = ConfigDict(extra="forbid")

    video_codecs: set[str] = Field(default_factory=set)
    audio_codecs: set[str] = Field(default_factory=set)
    containers: set[str] = Field(default_factory=set)

    @field_validator("video_codecs", "audio_codecs", "containers")
    @classmethod
    def normalize_capabilities(cls, values: set[str]) -> set[str]:
        normalized = {value.strip().casefold().lstrip(".") for value in values}
        if "" in normalized:
            raise ValueError("capability values cannot be empty")
        return normalized

    @property
    def has_any(self) -> bool:
        return bool(self.video_codecs or self.audio_codecs or self.containers)
