"""CRUD for user-owned auto-reply templates (used by reply nodes)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.models import ReplyTemplate
from app.schemas import ReplyTemplateCreate, ReplyTemplateUpdate

router = APIRouter(prefix="/api/reply-templates", tags=["reply-templates"])


def _serialize(tpl: ReplyTemplate) -> dict:
    return {
        "id": tpl.id,
        "name": tpl.name,
        "body": tpl.body,
        "updated_at": tpl.updated_at.isoformat(),
    }


def _get_owned(session: Session, principal: Principal, template_id: int) -> ReplyTemplate:
    tpl = session.get(ReplyTemplate, template_id)
    if not tpl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply template not found")
    if not principal.is_admin and tpl.owner_email != principal.email:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your reply template")
    return tpl


@router.get("")
def list_reply_templates(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    query = select(ReplyTemplate)
    if not principal.is_admin:
        query = query.where(ReplyTemplate.owner_email == principal.email)
    rows = session.exec(query.order_by(ReplyTemplate.name)).all()
    return [_serialize(t) for t in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_reply_template(
    body: ReplyTemplateCreate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Template name is required")
    tpl = ReplyTemplate(owner_email=principal.email, name=name, body=body.body)
    session.add(tpl)
    session.commit()
    session.refresh(tpl)
    return _serialize(tpl)


@router.put("/{template_id}")
def update_reply_template(
    template_id: int,
    body: ReplyTemplateUpdate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    tpl = _get_owned(session, principal, template_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Template name is required")
        tpl.name = name
    if body.body is not None:
        tpl.body = body.body
    tpl.updated_at = datetime.utcnow()
    session.add(tpl)
    session.commit()
    session.refresh(tpl)
    return _serialize(tpl)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reply_template(
    template_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    tpl = _get_owned(session, principal, template_id)
    session.delete(tpl)
    session.commit()
