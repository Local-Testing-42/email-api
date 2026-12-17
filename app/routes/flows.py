"""Flow CRUD. Users manage flows for their own mailbox; admins see all."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.engine.validation import raise_if_invalid
from app.models import Flow, Mailbox
from app.schemas import FlowCreate, FlowUpdate
from app.mailbox_access import get_user_mailbox_by_email, user_mailbox_ids
from app.team_access import can_access_flow, flow_ids_via_teams

router = APIRouter(prefix="/api/flows", tags=["flows"])


def _serialize(flow: Flow, mailbox_email: str) -> dict:
    return {
        "id": flow.id,
        "name": flow.name,
        "active": flow.active,
        "mailbox_id": flow.mailbox_id,
        "mailbox_email": mailbox_email,
        "owner_email": flow.owner_email,
        "document": flow.document,
        "updated_at": flow.updated_at.isoformat(),
    }


def _mailbox_for(session: Session, email: str) -> Mailbox | None:
    return session.exec(select(Mailbox).where(Mailbox.email == email.strip().lower())).first()


def _accessible_flow(session: Session, flow_id: int, principal: Principal) -> tuple[Flow, Mailbox]:
    flow = session.get(Flow, flow_id)
    if not flow:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Flow not found")
    mailbox = session.get(Mailbox, flow.mailbox_id)
    if not mailbox:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Flow mailbox not found")
    if not can_access_flow(session, flow, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your flow")
    return flow, mailbox


@router.get("")
def list_flows(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    mailboxes = {m.id: m.email for m in session.exec(select(Mailbox)).all()}
    allowed = user_mailbox_ids(session, principal)
    team_flow_ids = flow_ids_via_teams(session, principal)
    rows = session.exec(select(Flow)).all()
    out = []
    for flow in rows:
        email = mailboxes.get(flow.mailbox_id, "")
        if principal.is_admin or flow.mailbox_id in allowed or flow.id in team_flow_ids:
            out.append(_serialize(flow, email))
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_flow(
    body: FlowCreate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    target_email = (body.mailbox_email or principal.email).strip().lower()
    if not principal.is_admin:
        mailbox = get_user_mailbox_by_email(session, principal, target_email)
        if not mailbox:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Cannot create flows for a mailbox that is not linked to your account",
            )
    else:
        mailbox = _mailbox_for(session, target_email)
    if not mailbox:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Mailbox {target_email!r} is not integrated")
    document = body.document or {}
    if document.get("nodes"):
        raise_if_invalid(document)
    flow = Flow(
        mailbox_id=mailbox.id,
        owner_email=principal.email,
        name=body.name.strip() or "Untitled flow",
        document=document,
    )
    session.add(flow)
    session.commit()
    session.refresh(flow)
    return _serialize(flow, mailbox.email)


@router.get("/{flow_id}")
def get_flow(
    flow_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    flow, mailbox = _accessible_flow(session, flow_id, principal)
    return _serialize(flow, mailbox.email)


@router.put("/{flow_id}")
def update_flow(
    flow_id: int,
    body: FlowUpdate,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    flow, mailbox = _accessible_flow(session, flow_id, principal)
    if body.name is not None:
        flow.name = body.name.strip() or flow.name
    if body.active is not None:
        flow.active = body.active
    if body.document is not None:
        if body.document.get("nodes"):
            raise_if_invalid(body.document)
        flow.document = body.document
    flow.updated_at = datetime.utcnow()
    session.add(flow)
    session.commit()
    session.refresh(flow)
    return _serialize(flow, mailbox.email)


@router.delete("/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_flow(
    flow_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    flow, _ = _accessible_flow(session, flow_id, principal)
    session.delete(flow)
    session.commit()
