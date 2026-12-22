"""Tests for shared disk-space checks."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from lumabadger_server.storage import disk


@pytest.mark.parametrize(("free", "expected"), [(101, True), (100, False)])
def test_disk_space_available_uses_volume_buffer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    free: int,
    expected: bool,
) -> None:
    monkeypatch.setattr(
        disk.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, free=free),
    )

    assert disk.disk_space_available(tmp_path, 10) is expected


def test_disk_space_available_checks_existing_parent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Path] = []

    def fake_disk_usage(path: Path) -> SimpleNamespace:
        seen.append(path)
        if not path.exists():
            raise FileNotFoundError(path)
        return SimpleNamespace(total=1000, free=500)

    monkeypatch.setattr(disk.shutil, "disk_usage", fake_disk_usage)

    assert disk.disk_space_available(tmp_path / "missing" / "transcode", 10)
    assert seen == [tmp_path / "missing" / "transcode", tmp_path]
