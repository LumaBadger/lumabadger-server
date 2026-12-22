"""Opt-in packaging test for the built wheel and console script."""

import os
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

pytestmark = [
    pytest.mark.packaging,
    pytest.mark.skipif(
        os.environ.get("LUMABADGER_PACKAGING_TEST") != "1",
        reason="set LUMABADGER_PACKAGING_TEST=1 to build and install the wheel",
    ),
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _run(
    command: list[str], *, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        pytest.fail(
            f"command failed: {command}\nstdout:\n{exc.stdout}\nstderr:\n{exc.stderr}"
        )


def test_wheel_installs_console_script(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")

    dist = tmp_path / "dist"
    env = os.environ | {
        "UV_TOOL_DIR": str(tmp_path / "tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
        "LUMABADGER_HOME": str(tmp_path / "home"),
    }

    _run([uv, "build", "--wheel", "--out-dir", str(dist)], env=env)
    wheel = next(dist.glob("lumabadger_server-*.whl"))
    with ZipFile(wheel) as archive:
        icon = archive.read("lumabadger_server/admin/icon.png")
        assert icon == (PROJECT_ROOT / "docs/assets/icon.png").read_bytes()
    _run([uv, "tool", "install", "--force", str(wheel)], env=env)

    executable = tmp_path / "bin" / "lumabadger-server"
    help_result = _run([str(executable), "--help"], env=env)
    assert "Usage:" in help_result.stdout

    version_result = _run([str(executable), "--version"], env=env)
    lines = version_result.stdout.splitlines()
    assert lines[0].startswith("lumabadger-server ")
    assert lines[1].startswith("Configuration: ")
    assert lines[2].startswith("ffmpeg: ")
