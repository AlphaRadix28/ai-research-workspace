"""Bearer APP_TOKEN authentication dependency with constant-time comparison."""

from __future__ import annotations

import hmac

from fastapi import Depends, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings, get_settings
from app.schemas import WorkspaceError

_bearer_scheme = HTTPBearer(auto_error=False)


def verify_app_token(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> str:
    """Validate Bearer APP_TOKEN using constant-time comparison."""
    try:
        expected = settings.require_app_token()
    except RuntimeError as exc:
        raise WorkspaceError(500, "unauthorized", str(exc)) from exc

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise WorkspaceError(401, "unauthorized", "Missing Bearer token.")

    provided = credentials.credentials
    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise WorkspaceError(401, "unauthorized", "Invalid API token.")

    return "authenticated"
