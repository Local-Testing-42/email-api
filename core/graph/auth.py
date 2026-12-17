"""Microsoft Graph token acquisition.

Ported from ccais-email-service (global_utils/ms365_auth.py), trimmed to the
ROPC service-account path used by the demo. The service account signs in and
acts on mailboxes users link in the app. Prod will move to app-only Graph +
Application Access Policy; the client wrapper does not care which is used.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import msal

logger = logging.getLogger(__name__)

GRAPH_SCOPE = ["https://graph.microsoft.com/.default"]


def acquire_token_ropc(
    *,
    tenant_id: str,
    client_id: str,
    client_secret: str,
    username: str,
    password: str,
) -> str:
    """Return a Graph access token via ROPC. Raises RuntimeError on failure."""
    authority = f"https://login.microsoftonline.com/{tenant_id}"
    app = msal.ConfidentialClientApplication(
        client_id=client_id,
        client_credential=client_secret,
        authority=authority,
    )
    result: dict[str, Any] | None = app.acquire_token_by_username_password(
        username=username,
        password=password,
        scopes=GRAPH_SCOPE,
    )
    if not result or "access_token" not in result:
        err = (
            (result or {}).get("error_description")
            or (result or {}).get("error")
            or json.dumps(result or {})
        )
        logger.error("MSAL token acquisition failed: %s", err)
        raise RuntimeError(f"Failed to acquire Graph token: {err}")
    return str(result["access_token"])
