"""Tests for path redaction helpers."""

from pathlib import Path

from lumabadger_server.redaction import redact_path


def test_redact_path_replaces_every_occurrence() -> None:
    media_path = Path("/Volumes/Media/Private/clip.mkv")

    result = redact_path(
        f"Could not open {media_path}: {media_path} is unreadable",
        media_path,
    )

    assert result == "Could not open <media>: <media> is unreadable"
    assert str(media_path) not in result


def test_redact_path_leaves_other_text_unchanged() -> None:
    assert redact_path("invalid media", Path("/media/clip.mp4")) == "invalid media"
