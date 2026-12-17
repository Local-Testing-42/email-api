"""Mailbox directory + preload (inbox counts + folder tree)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from core.graph.client import GraphHttpError
from core.graph.mailbox import (
    get_child_folder_nodes,
    get_folder_tree,
    get_inbox_folder_id,
    get_mail_folder_counts,
    graph_mail_access_error,
    resolve_graph_mailbox,
)
from app.auth import Principal, current_principal
from app.db import get_session
from app.models import Mailbox, Tenant
from app.schemas import AddMailboxRequest
from app.services import graph_client
from app.mailbox_access import (
    _find_mailbox_by_email,
    _serialize_mailbox,
    add_user_mailbox,
    all_mailboxes,
    get_user_mailbox,
    get_user_mailbox_by_email,
    remove_user_mailbox,
    user_mailboxes,
)
from app.mailbox_verification import consume_verification_code, send_verification_code
from app.settings import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/mailboxes", tags=["mailboxes"])


def _preload_mailbox(client, mailbox: Mailbox) -> dict:
    user, mail_owner = resolve_graph_mailbox(client, mailbox.email)
    inbox_id = get_inbox_folder_id(client, mail_owner)
    counts = get_mail_folder_counts(client, mail_owner, inbox_id)
    tree = get_folder_tree(client, mail_owner, max_depth=2)
    return {
        "mailbox_id": mailbox.id,
        "email": mailbox.email,
        "display_name": user.get("displayName") or mailbox.display_name or mailbox.email,
        "inbox": counts,
        "folders": tree,
    }


@router.get("")
def list_mailboxes(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    rows = all_mailboxes(session) if principal.is_admin else user_mailboxes(session, principal)
    return [_serialize_mailbox(mb) for mb in rows]


@router.get("/me")
def my_mailboxes(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    mailboxes = user_mailboxes(session, principal)
    primary = mailboxes[0] if mailboxes else None
    return {
        "mailboxes": [_serialize_mailbox(mb) for mb in mailboxes],
        "primary_mailbox_id": primary.id if primary else None,
    }


def _verification_required(_principal: Principal, _mailbox_email: str) -> bool:
    return True


def _register_integrated_mailbox(session: Session, email: str, display_name: str) -> Mailbox:
    """Sync the registry with what Graph just proved: the service account can read this inbox."""
    mb = _find_mailbox_by_email(session, email)
    if mb:
        if not mb.integrated or (display_name and mb.display_name != display_name):
            mb.integrated = True
            if display_name:
                mb.display_name = display_name
            session.add(mb)
            session.commit()
        return mb

    tenant = session.exec(select(Tenant)).first()
    if not tenant:
        tenant = Tenant(name="Demo Tenant")
        session.add(tenant)
        session.flush()
    mb = Mailbox(tenant_id=tenant.id, email=email, display_name=display_name or email, integrated=True)
    session.add(mb)
    session.commit()
    session.refresh(mb)
    return mb


def _live_mailbox_check(session: Session, target: str) -> dict:
    """Probe Graph with the service account: does the mailbox exist, and can we read its inbox?"""
    client = graph_client()

    try:
        user, mail_owner = resolve_graph_mailbox(client, target)
    except RuntimeError as e:
        return {"exists": False, "integrated": False, "display_name": None, "detail": str(e)}
    except GraphHttpError as e:
        return {
            "exists": False,
            "integrated": False,
            "display_name": None,
            "detail": str(graph_mail_access_error(e, mailbox_email=target)),
        }

    display_name = str(user.get("displayName") or target)
    try:
        get_inbox_folder_id(client, mail_owner)
    except GraphHttpError as e:
        return {
            "exists": True,
            "integrated": False,
            "display_name": display_name,
            "detail": str(graph_mail_access_error(e, mailbox_email=target)),
        }
    except RuntimeError as e:
        return {"exists": True, "integrated": False, "display_name": display_name, "detail": str(e)}

    _register_integrated_mailbox(session, target, display_name)
    return {"exists": True, "integrated": True, "display_name": display_name, "detail": None}


@router.get("/check")
def check_mailbox(
    email: str,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    target = email.strip().lower()
    if not target:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mailbox email is required.")

    linked = get_user_mailbox_by_email(session, principal, target)

    if settings.graph_configured:
        try:
            live = _live_mailbox_check(session, target)
        except RuntimeError as e:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"Could not reach Microsoft Graph: {e}"
            ) from e
    else:
        mb = linked or _find_mailbox_by_email(session, target)
        live = {
            "exists": mb is not None,
            "integrated": bool(mb.integrated) if mb else False,
            "display_name": mb.display_name if mb else None,
            "detail": "Graph is not configured; falling back to the mailbox registry.",
        }

    return {
        "email": target,
        "already_linked": linked is not None,
        "requires_verification": (
            live["integrated"] and linked is None and _verification_required(principal, target)
        ),
        **live,
    }


@router.post("/me/verification", status_code=status.HTTP_202_ACCEPTED)
def send_mailbox_verification(
    body: AddMailboxRequest,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    target = body.email.strip().lower()
    if not target:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mailbox email is required.")

    mb = _find_mailbox_by_email(session, target)
    if not mb or not mb.integrated:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Mailbox {target!r} is not integrated yet.",
        )
    if get_user_mailbox_by_email(session, principal, target):
        return {
            "email": target,
            "sent": False,
            "already_linked": True,
            "expires_in_seconds": 0,
        }

    if not settings.graph_configured:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Graph is not configured; cannot email a verification code.",
        )

    try:
        return send_verification_code(session, graph_client(), principal.email, target)
    except GraphHttpError as e:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Could not email verification code via Graph: {e}",
        ) from e
    except RuntimeError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.post("/me", status_code=status.HTTP_201_CREATED)
def add_my_mailbox(
    body: AddMailboxRequest,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    target = body.email.strip().lower()
    if _verification_required(principal, target) and not get_user_mailbox_by_email(
        session, principal, target
    ):
        if not (body.code or "").strip():
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Verify inbox access first - we emailed a code to this mailbox.",
            )
        problem = consume_verification_code(session, principal.email, target, body.code or "")
        if problem:
            raise HTTPException(status.HTTP_403_FORBIDDEN, problem)

    try:
        mb = add_user_mailbox(session, principal, target)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return _serialize_mailbox(mb)


@router.delete("/me/{mailbox_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_my_mailbox(
    mailbox_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    if principal.is_admin:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Admins manage mailboxes in the admin view.")
    try:
        remove_user_mailbox(session, principal, mailbox_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@router.get("/me/preload")
def preload_my_mailbox(
    mailbox_id: int | None = None,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    """Legacy preload endpoint; prefer GET /api/mailboxes/{id}/preload."""
    mailboxes = user_mailboxes(session, principal)
    if not mailboxes:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No mailboxes linked to your account.")

    target_id = mailbox_id if mailbox_id is not None else mailboxes[0].id
    if target_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mailbox is not linked to your account.")
    return _do_preload(session, principal, target_id)


def _do_preload(session: Session, principal: Principal, mailbox_id: int) -> dict:
    mb = get_user_mailbox(session, principal, mailbox_id)
    if not mb:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mailbox is not linked to your account.")
    if not mb.integrated:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mailbox is not integrated.")

    client = graph_client()
    try:
        return _preload_mailbox(client, mb)
    except GraphHttpError as e:
        me = None
        try:
            me_data = client.request_json("GET", "v1.0/me?$select=userPrincipalName,mail")
            me = me_data.get("userPrincipalName") or me_data.get("mail")
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            str(graph_mail_access_error(e, mailbox_email=mb.email, signed_in=me)),
        ) from e
    except RuntimeError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("preload failed for mailbox_id=%s", mailbox_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Graph preload failed: {e}") from e


@router.get("/{mailbox_id}/preload")
def preload_mailbox(
    mailbox_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    """Read-only Graph: resolve a linked mailbox and return inbox counts + folder tree."""
    return _do_preload(session, principal, mailbox_id)


@router.get("/{mailbox_id}/folders")
def mailbox_folder_children(
    mailbox_id: int,
    parent_id: str,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    """One level of child folders under parent_id, for lazy tree expansion."""
    mb = get_user_mailbox(session, principal, mailbox_id)
    if not mb:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mailbox is not linked to your account.")
    if not mb.integrated:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mailbox is not integrated.")

    client = graph_client()
    try:
        _user, mail_owner = resolve_graph_mailbox(client, mb.email)
        return get_child_folder_nodes(client, mail_owner, parent_id)
    except GraphHttpError as e:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            str(graph_mail_access_error(e, mailbox_email=mb.email)),
        ) from e
    except RuntimeError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
