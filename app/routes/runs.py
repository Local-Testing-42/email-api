"""Dry-run a flow and return results. No mail is ever modified."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from core.graph.client import GraphHttpError
from core.graph.mailbox import graph_mail_access_error, resolve_graph_mailbox
from app.auth import Principal, current_principal
from app.db import get_session
from app.engine.context import NodeDeps
from app.engine.interpreter import run_flow, run_flow_events
from app.engine.validation import raise_if_invalid
from app.models import ClassificationTemplate, Flow, Mailbox, ReplyTemplate, Run
from app.services import graph_client, litellm_client, owui_client
from app.mailbox_access import get_user_mailbox_by_email, user_mailboxes, user_mailbox_ids
from app.team_access import can_access_flow
from app.settings import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/runs", tags=["runs"])


class DryRunRequest(BaseModel):
    flow_id: int | None = None
    document: dict[str, Any] | None = None
    mailbox_email: str | None = None


def _mailbox_email_for_run(
    session: Session,
    principal: Principal,
    flow: Flow | None,
    override_email: str | None = None,
) -> str:
    if override_email:
        return override_email.strip().lower()
    if flow is not None:
        mailbox = session.get(Mailbox, flow.mailbox_id)
        if mailbox:
            return mailbox.email
    linked = user_mailboxes(session, principal)
    if linked:
        return linked[0].email
    return principal.email


def _resolve_dry_run(
    body: DryRunRequest,
    principal: Principal,
    session: Session,
) -> tuple[dict[str, Any], Flow | None, str]:
    flow: Flow | None = None
    if body.flow_id is not None:
        flow = session.get(Flow, body.flow_id)
        if not flow:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Flow not found")

    document = body.document if body.document is not None else (flow.document if flow else None)
    if not document or not (document.get("nodes")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No flow document with nodes to run")
    raise_if_invalid(document)

    mailbox_email = _mailbox_email_for_run(session, principal, flow, body.mailbox_email)
    if not principal.is_admin:
        if flow is not None and not can_access_flow(session, flow, principal):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your flow")
        if not get_user_mailbox_by_email(session, principal, mailbox_email):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your mailbox")
    return document, flow, mailbox_email


def _load_reply_templates(session: Session) -> dict[str, dict[str, str]]:
    rows = session.exec(select(ReplyTemplate)).all()
    return {str(t.id): {"name": t.name, "body": t.body} for t in rows if t.id is not None}


def _load_classification_templates(session: Session) -> dict[str, dict[str, str]]:
    rows = session.exec(select(ClassificationTemplate)).all()
    return {
        str(t.id): {"name": t.name, "categories": t.categories, "rules": t.rules}
        for t in rows
        if t.id is not None
    }


def _build_deps(
    client,
    mailbox_email: str,
    session: Session,
    *,
    mailbox_id: int | None = None,
    owner_email: str = "",
) -> NodeDeps:
    _user, mail_owner = resolve_graph_mailbox(client, mailbox_email)
    owui, model = owui_client()
    litellm = litellm_client() if settings.litellm_configured else None
    if mailbox_id is None:
        mb = session.exec(select(Mailbox).where(Mailbox.email == mailbox_email.strip().lower())).first()
        mailbox_id = mb.id if mb else None
    return NodeDeps(
        graph=client,
        user_id=mail_owner,
        mailbox_email=mailbox_email,
        owui=owui,
        model=model,
        max_messages=settings.dryrun_max_messages,
        litellm=litellm,
        litellm_default_model=settings.litellm_default_model,
        litellm_embedding_model=settings.litellm_embedding_model,
        reply_templates=_load_reply_templates(session),
        classification_templates=_load_classification_templates(session),
        db=session,
        mailbox_id=mailbox_id,
        owner_email=owner_email,
    )


def _graph_error_message(client, exc: GraphHttpError, *, mailbox_email: str) -> str:
    me = None
    try:
        me_data = client.request_json("GET", "v1.0/me?$select=userPrincipalName,mail")
        me = me_data.get("userPrincipalName") or me_data.get("mail")
    except Exception:  # noqa: BLE001
        pass
    return str(graph_mail_access_error(exc, mailbox_email=mailbox_email, signed_in=me))


def _run_status(result: dict[str, Any]) -> str:
    node_log = result.get("node_log") or []
    if any(entry.get("status") == "error" for entry in node_log):
        return "error"
    return "ok"


def _save_run(session: Session, flow: Flow, mailbox_email: str, result: dict[str, Any]) -> None:
    run = Run(
        flow_id=flow.id,
        mailbox_email=mailbox_email,
        status=_run_status(result),
        dry_run=True,
        result=result,
    )
    session.add(run)
    session.commit()


def _save_failed_run(session: Session, flow: Flow | None, mailbox_email: str, message: str) -> None:
    if flow is None:
        return
    run = Run(
        flow_id=flow.id,
        mailbox_email=mailbox_email,
        status="error",
        dry_run=True,
        result={"error": message, "node_log": []},
    )
    session.add(run)
    session.commit()


def _serialize_run(run: Run, flow_name: str, *, include_result: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": run.id,
        "flow_id": run.flow_id,
        "flow_name": flow_name,
        "mailbox_email": run.mailbox_email,
        "status": run.status,
        "dry_run": run.dry_run,
        "created_at": run.created_at.isoformat(),
        "message_count": (run.result or {}).get("message_count", 0),
    }
    if include_result:
        data["result"] = run.result or {}
    return data


def _sse_bytes(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")


def _dry_run_event_stream(
    document: dict[str, Any],
    flow: Flow | None,
    mailbox_email: str,
    session: Session,
    owner_email: str = "",
) -> Iterator[bytes]:
    client = graph_client()
    try:
        deps = _build_deps(
            client, mailbox_email, session, owner_email=owner_email
        )
    except GraphHttpError as e:
        message = _graph_error_message(client, e, mailbox_email=mailbox_email)
        _save_failed_run(session, flow, mailbox_email, message)
        yield _sse_bytes("error", {"message": message})
        return
    except RuntimeError as e:
        _save_failed_run(session, flow, mailbox_email, str(e))
        yield _sse_bytes("error", {"message": str(e)})
        return

    try:
        for event, payload in run_flow_events(document, deps):
            if event == "complete":
                payload = {**payload, "mailbox_email": mailbox_email}
            yield _sse_bytes(event, payload)
            if event == "complete" and flow is not None:
                _save_run(session, flow, mailbox_email, payload["result"])
    except GraphHttpError as e:
        message = _graph_error_message(client, e, mailbox_email=mailbox_email)
        _save_failed_run(session, flow, mailbox_email, message)
        yield _sse_bytes("error", {"message": message})
    except RuntimeError as e:
        _save_failed_run(session, flow, mailbox_email, str(e))
        yield _sse_bytes("error", {"message": str(e)})
    except Exception as e:  # noqa: BLE001
        logger.exception("dry-run stream failed")
        _save_failed_run(session, flow, mailbox_email, f"Dry-run failed: {e}")
        yield _sse_bytes("error", {"message": f"Dry-run failed: {e}"})


@router.post("/dry-run")
def dry_run(
    body: DryRunRequest,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    document, flow, mailbox_email = _resolve_dry_run(body, principal, session)

    client = graph_client()
    try:
        deps = _build_deps(client, mailbox_email, session, owner_email=principal.email)
        result = run_flow(document, deps)
    except GraphHttpError as e:
        message = _graph_error_message(client, e, mailbox_email=mailbox_email)
        _save_failed_run(session, flow, mailbox_email, message)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, message) from e
    except RuntimeError as e:
        _save_failed_run(session, flow, mailbox_email, str(e))
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    except Exception as e:  # noqa: BLE001
        logger.exception("dry-run failed")
        _save_failed_run(session, flow, mailbox_email, f"Dry-run failed: {e}")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Dry-run failed: {e}") from e

    if flow is not None:
        _save_run(session, flow, mailbox_email, result)

    return {"mailbox_email": mailbox_email, "dry_run": True, "result": result}


@router.post("/dry-run/stream")
def dry_run_stream(
    body: DryRunRequest,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> StreamingResponse:
    document, flow, mailbox_email = _resolve_dry_run(body, principal, session)
    return StreamingResponse(
        _dry_run_event_stream(
            document, flow, mailbox_email, session, owner_email=principal.email
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _accessible_flows(session: Session, principal: Principal) -> dict[int, Flow]:
    if principal.is_admin:
        rows = session.exec(select(Flow)).all()
    else:
        allowed = user_mailbox_ids(session, principal)
        rows = session.exec(select(Flow).where(Flow.mailbox_id.in_(allowed))).all() if allowed else []
    return {f.id: f for f in rows if f.id is not None}


@router.get("")
def list_runs(
    flow_id: int | None = None,
    limit: int = 50,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    flows = _accessible_flows(session, principal)

    if flow_id is not None:
        if flow_id not in flows:
            flow = session.get(Flow, flow_id)
            if not flow:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Flow not found")
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your flow")
        query = select(Run).where(Run.flow_id == flow_id)
    else:
        if not flows:
            return []
        query = select(Run).where(Run.flow_id.in_(flows.keys()))

    limit = max(1, min(limit, 200))
    rows = session.exec(query.order_by(Run.created_at.desc()).limit(limit)).all()
    return [_serialize_run(r, flows[r.flow_id].name) for r in rows]


@router.get("/{run_id}")
def get_run(
    run_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    run = session.get(Run, run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    flows = _accessible_flows(session, principal)
    flow = flows.get(run.flow_id)
    if flow is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your run")
    return _serialize_run(run, flow.name, include_result=True)
