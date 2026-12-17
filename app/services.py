"""Wire the ported core clients to the app's settings.

Provides a lazily-built, briefly-cached GraphClient (ROPC token) and an OWUI
client. Kept simple for the demo; prod would use app-only Graph + a token cache.
"""
from __future__ import annotations

import logging
import time

from core.graph.auth import acquire_token_ropc
from core.graph.client import GraphClient
from core.litellm.client import LiteLLMClient
from core.owui.client import OwuiCompletions
from app.settings import settings

logger = logging.getLogger(__name__)

_TOKEN_TTL_SECONDS = 45 * 60
_token_value: str | None = None
_token_acquired_at: float = 0.0


def _graph_token() -> str:
    global _token_value, _token_acquired_at
    now = time.time()
    if _token_value and (now - _token_acquired_at) < _TOKEN_TTL_SECONDS:
        return _token_value
    if not settings.graph_configured:
        raise RuntimeError("Graph is not configured (set AZURE_*/GRAPH_* in .env).")
    token = acquire_token_ropc(
        tenant_id=settings.azure_tenant_id,
        client_id=settings.azure_client_id,
        client_secret=settings.azure_client_secret,
        username=settings.graph_username,
        password=settings.graph_password,
    )
    _token_value, _token_acquired_at = token, now
    logger.info("Acquired fresh Graph token (ROPC).")
    return token


def graph_client() -> GraphClient:
    return GraphClient(_graph_token())


def owui_client() -> tuple[OwuiCompletions, str]:
    if not settings.owui_configured:
        raise RuntimeError("Open WebUI is not configured (set OWUI_* in .env).")
    return OwuiCompletions(settings.owui_api_key, settings.owui_base_url), settings.owui_model


def litellm_client() -> LiteLLMClient:
    if not settings.litellm_configured:
        raise RuntimeError("LiteLLM is not configured (set LITELLM_* in .env).")
    return LiteLLMClient(settings.litellm_api_key, settings.litellm_base_url)
