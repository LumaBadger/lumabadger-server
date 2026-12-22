"""HTTP mapping for macOS privacy (TCC) denials."""

from fastapi import HTTPException

from lumabadger_server.core.browser import SourcePermissionError
from lumabadger_server.macos import tcc


def permission_denied_error(exc: SourcePermissionError) -> HTTPException:
    """Return the 403 response for a denied source read."""
    return HTTPException(
        status_code=403,
        detail=tcc.describe_permission_denial(exc.path),
    )
