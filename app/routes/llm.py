"""LLM helper endpoints (LiteLLM model listing for the chat bot node)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import Principal, current_principal
from app.services import litellm_client
from app.settings import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/llm", tags=["llm"])


@router.get("/models")
def list_models(_: Principal = Depends(current_principal)) -> dict:
    if not settings.litellm_configured:
        return {"configured": False, "models": [], "default_model": ""}
    try:
        models = litellm_client().list_models()
    except RuntimeError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("LiteLLM model listing failed")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Model listing failed: {e}") from e
    return {
        "configured": True,
        "models": models,
        "default_model": settings.litellm_default_model,
    }
