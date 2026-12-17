"""Template gallery (seeded, incl. the ported ACE flow)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.models import Template

router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.get("")
def list_templates(
    _: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    rows = session.exec(select(Template)).all()
    return [
        {"id": t.id, "key": t.key, "name": t.name,
         "description": t.description, "document": t.document}
        for t in rows
    ]
