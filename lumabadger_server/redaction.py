"""Helpers for keeping filesystem paths out of logs and error messages."""

from pathlib import Path

MEDIA_PLACEHOLDER = "<media>"


def redact_path(text: str, path: str | Path) -> str:
    """Replace a filesystem path in text with a placeholder."""
    path_text = str(path)
    if not path_text:
        return text
    return text.replace(path_text, MEDIA_PLACEHOLDER)
