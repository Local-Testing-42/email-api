"""Team listing and shared-flow contribute endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.mailbox_access import user_mailbox_ids
from app.models import Flow, Mailbox, Team, TeamFlow, TeamMember
from app.team_access import is_team_member, user_team_ids

router = APIRouter(prefix="/api/teams", tags=["teams"])


def _serialize_team(session: Session, team: Team) -> dict:
    members = session.exec(select(TeamMember).where(TeamMember.team_id == team.id)).all()
    flow_count = len(session.exec(select(TeamFlow).where(TeamFlow.team_id == team.id)).all())
    return {
        "id": team.id,
        "key": team.key,
        "name": team.name,
        "description": team.description,
        "member_count": len(members),
        "members": [
            {"email": m.user_email, "joined_at": m.created_at.isoformat()}
            for m in members
        ],
        "flow_count": flow_count,
        "created_at": team.created_at.isoformat(),
    }


def _serialize_flow(flow: Flow, mailbox_email: str, shared_by: str = "") -> dict:
    return {
        "id": flow.id,
        "name": flow.name,
        "active": flow.active,
        "mailbox_id": flow.mailbox_id,
        "mailbox_email": mailbox_email,
        "owner_email": flow.owner_email,
        "document": flow.document,
        "updated_at": flow.updated_at.isoformat(),
        "shared_by_email": shared_by,
    }


@router.get("")
def list_teams(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    if principal.is_admin:
        teams = session.exec(select(Team).order_by(Team.name)).all()
    else:
        team_ids = user_team_ids(session, principal)
        if not team_ids:
            return []
        teams = session.exec(select(Team).where(Team.id.in_(team_ids)).order_by(Team.name)).all()
    return [_serialize_team(session, t) for t in teams]


@router.get("/{team_id}")
def get_team(
    team_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    team = session.get(Team, team_id)
    if not team:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    if not is_team_member(session, team_id, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this team")
    return _serialize_team(session, team)


@router.get("/{team_id}/flows")
def list_team_flows(
    team_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    team = session.get(Team, team_id)
    if not team:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    if not is_team_member(session, team_id, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this team")
    links = session.exec(select(TeamFlow).where(TeamFlow.team_id == team_id)).all()
    mailboxes = {m.id: m.email for m in session.exec(select(Mailbox)).all()}
    out = []
    for link in links:
        flow = session.get(Flow, link.flow_id)
        if not flow:
            continue
        out.append(_serialize_flow(flow, mailboxes.get(flow.mailbox_id, ""), link.shared_by_email))
    return out


@router.post("/{team_id}/flows/{flow_id}", status_code=status.HTTP_201_CREATED)
def share_flow(
    team_id: int,
    flow_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    team = session.get(Team, team_id)
    if not team:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    if not is_team_member(session, team_id, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this team")
    flow = session.get(Flow, flow_id)
    if not flow:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Flow not found")
    if not principal.is_admin and flow.mailbox_id not in user_mailbox_ids(session, principal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Can only share flows from mailboxes linked to your account",
        )
    existing = session.exec(
        select(TeamFlow).where(TeamFlow.team_id == team_id, TeamFlow.flow_id == flow_id)
    ).first()
    if existing:
        mailbox = session.get(Mailbox, flow.mailbox_id)
        return _serialize_flow(flow, mailbox.email if mailbox else "", existing.shared_by_email)
    link = TeamFlow(team_id=team_id, flow_id=flow_id, shared_by_email=principal.email)
    session.add(link)
    session.commit()
    mailbox = session.get(Mailbox, flow.mailbox_id)
    return _serialize_flow(flow, mailbox.email if mailbox else "", principal.email)


@router.delete("/{team_id}/flows/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
def unshare_flow(
    team_id: int,
    flow_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    if not is_team_member(session, team_id, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this team")
    link = session.exec(
        select(TeamFlow).where(TeamFlow.team_id == team_id, TeamFlow.flow_id == flow_id)
    ).first()
    if not link:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shared flow not found")
    session.delete(link)
    session.commit()
