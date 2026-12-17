"""CRUD for user-owned classification templates (used by classify nodes)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.models import ClassificationTemplate
from app.schemas import ClassificationTemplateCreate, ClassificationTemplateUpdate

router = APIRouter(prefix="/api/classification-templates", tags=["classification-templates"])


def _serialize(tpl: ClassificationTemplate) -> dict:
    return {
        "id": tpl.id,
        "name": tpl.name,
        "categories": tpl.categories,
        "rules": tpl.rules,
        "updated_at": tpl.updated_at.isoformat(),
    }


def _get_owned(session: Session, principal: Principal, template_id: int) -> ClassificationTemplate:
    tpl = session.get(ClassificationTemplate, template_id)
    if not tpl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Classification template not found")
    if not principal.is_admin and tpl.owner_email != principal.email:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your classification template")
    return tpl


@router.get("")
def list_classification_templates(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    query = select(ClassificationTemplate)
    if not principal.is_admin:
        query = query.where(ClassificationTemplate.owner_email == principal.email)
    rows = session.exec(query.order_by(ClassificationTemplate.name)).all()
    return [_serialize(t) for t in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_classification_template(
    body: ClassificationTemplateCreate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Template name is required")
    tpl = ClassificationTemplate(
        owner_email=principal.email, name=name,
        categories=body.categories, rules=body.rules,
    )
    session.add(tpl)
    session.commit()
    session.refresh(tpl)
    return _serialize(tpl)


@router.put("/{template_id}")
def update_classification_template(
    template_id: int,
    body: ClassificationTemplateUpdate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    tpl = _get_owned(session, principal, template_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Template name is required")
        tpl.name = name
    if body.categories is not None:
        tpl.categories = body.categories
    if body.rules is not None:
        tpl.rules = body.rules
    tpl.updated_at = datetime.utcnow()
    session.add(tpl)
    session.commit()
    session.refresh(tpl)
    return _serialize(tpl)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_classification_template(
    template_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    tpl = _get_owned(session, principal, template_id)
    session.delete(tpl)
    session.commit()
