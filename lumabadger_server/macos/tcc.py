"""Detection and messaging for macOS privacy (TCC) denials.

A server started by launchd runs without a user session, so macOS never
shows a consent prompt for protected locations such as ``~/Desktop``,
``~/Documents``, ``~/Downloads``, or the Photos library. Reads fail with
``EPERM`` until the server binary is granted Full Disk Access.
"""

import errno
import plistlib
import sys
from pathlib import Path

from lumabadger_server import runtime

PROTECTED_AREAS: tuple[tuple[str, str], ...] = (
    ("Desktop", "Desktop"),
    ("Documents", "Documents"),
    ("Downloads", "Downloads"),
)
PHOTOS_LIBRARY_NAME = "Photos Library.photoslibrary"
PHOTOS_LIBRARY_LABEL = "the Photos library"
FULL_DISK_ACCESS_PATH = "System Settings > Privacy & Security > Full Disk Access"


def is_permission_error(error: BaseException) -> bool:
    """Return whether an exception is a macOS privacy or access denial."""
    if isinstance(error, PermissionError):
        return True
    return isinstance(error, OSError) and error.errno in {
        errno.EPERM,
        errno.EACCES,
    }


def protected_area_label(path: str | Path) -> str | None:
    """Return a label for the protected area that contains ``path``."""
    candidate = Path(path).expanduser()
    home = Path.home()
    photos_library = home / "Pictures" / PHOTOS_LIBRARY_NAME
    if candidate == photos_library or photos_library in candidate.parents:
        return PHOTOS_LIBRARY_LABEL
    for directory_name, label in PROTECTED_AREAS:
        area = home / directory_name
        if candidate == area or area in candidate.parents:
            return label
    return None


def launch_agent_executable() -> Path | None:
    """Return the executable the LaunchAgent runs, when one is installed."""
    plist_path = runtime.launch_agent_plist_path()
    try:
        payload = plistlib.loads(plist_path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    arguments = payload.get("ProgramArguments")
    if not isinstance(arguments, list) or not arguments:
        return None
    executable = arguments[0]
    if not isinstance(executable, str) or not executable:
        return None
    return Path(executable)


def server_binary_path() -> Path:
    """Return the executable macOS should grant privacy permission to."""
    launched = launch_agent_executable()
    if launched is not None:
        return launched
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        candidate = Path(argv0).expanduser()
        if candidate.is_file():
            return candidate.resolve()
    return Path(sys.executable)


def describe_permission_denial(
    path: str | Path,
    *,
    binary_path: str | Path | None = None,
) -> str:
    """Return an actionable message for a macOS privacy denial."""
    binary = Path(binary_path) if binary_path is not None else server_binary_path()
    label = protected_area_label(path)
    location = f"the {label}" if label is not None else "a protected location"
    return (
        f"macOS blocked the server from reading {location}. "
        "A server started by launchd cannot show a permission prompt. "
        f"Grant Full Disk Access to {binary} in {FULL_DISK_ACCESS_PATH}, "
        "then restart the server."
    )
