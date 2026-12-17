"""ccais-email-platform-api (Demo MVP) entrypoint.

FastAPI app that serves the platform API and runs the dry-run engine inline.
Run locally:  uvicorn app.main:app --reload
"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.db import init_db
from app.routes import (
    classification_templates,
    flows,
    llm,
    mailboxes,
    rag,
    reply_templates,
    runs,
    session,
    teams,
    templates,
)
from app.seed import seed
from app.settings import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("ccais-email-platform-api")

app = FastAPI(title="CCAIS Email Platform API (Demo)", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin, "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(session.router)
app.include_router(mailboxes.router)
app.include_router(flows.router)
app.include_router(teams.router)
app.include_router(rag.router)
app.include_router(templates.router)
app.include_router(runs.router)
app.include_router(llm.router)
app.include_router(reply_templates.router)
app.include_router(classification_templates.router)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    seed()
    logger.info(
        "Startup complete. graph_configured=%s owui_configured=%s",
        settings.graph_configured, settings.owui_configured,
    )


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "graph_configured": settings.graph_configured,
        "owui_configured": settings.owui_configured,
        "litellm_configured": settings.litellm_configured,
    }
