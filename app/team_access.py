"""Team access helpers: membership sync from group claims + flow ACL."""
from __future__ import annotations

from sqlmodel import Session, select

from app.auth import Principal
from app.mailbox_access import user_mailbox_ids
from app.models import Flow, Team, TeamFlow, TeamMember
from app.seed import DEMO_TEAMS

TEAM_LABELS = {t["key"]: t for t in DEMO_TEAMS}


def upsert_team(session: Session, key: str) -> Team:
    key = key.strip().lower()
    team = session.exec(select(Team).where(Team.key == key)).first()
    meta = TEAM_LABELS.get(key, {})
    if team:
        if meta:
            team.name = meta.get("name") or team.name
            team.description = meta.get("description") or team.description
            session.add(team)
        return team
    name = meta.get("name") or key.replace("-", " ").title()
    description = meta.get("description") or ""
    team = Team(key=key, name=name, description=description)
    session.add(team)
    session.flush()
    return team


def sync_memberships_from_groups(session: Session, email: str, groups: list[str]) -> list[Team]:
    """Upsert teams + membership for claim groups; prune claim-synced memberships not on token."""
    email = email.strip().lower()
    claim_keys = {g.strip().lower() for g in groups if g and g.strip()}
    teams: list[Team] = []
    for key in claim_keys:
        team = upsert_team(session, key)
        teams.append(team)
        existing = session.exec(
            select(TeamMember).where(
                TeamMember.team_id == team.id,
                TeamMember.user_email == email,
            )
        ).first()
        if not existing:
            session.add(TeamMember(team_id=team.id, user_email=email))

    current = session.exec(select(TeamMember).where(TeamMember.user_email == email)).all()
    for row in current:
        team = session.get(Team, row.team_id)
        if team and team.key not in claim_keys:
            session.delete(row)

    session.commit()
    return teams


def user_team_ids(session: Session, principal: Principal) -> set[int]:
    if principal.is_admin:
        return {t.id for t in session.exec(select(Team)).all() if t.id is not None}
    rows = session.exec(
        select(TeamMember.team_id).where(TeamMember.user_email == principal.email)
    ).all()
    return set(rows)


def flow_ids_via_teams(session: Session, principal: Principal) -> set[int]:
    team_ids = user_team_ids(session, principal)
    if not team_ids:
        return set()
    rows = session.exec(select(TeamFlow).where(TeamFlow.team_id.in_(team_ids))).all()
    return {r.flow_id for r in rows}


def can_access_flow(session: Session, flow: Flow, principal: Principal) -> bool:
    if principal.is_admin:
        return True
    if flow.mailbox_id in user_mailbox_ids(session, principal):
        return True
    return flow.id in flow_ids_via_teams(session, principal) if flow.id else False


def is_team_member(session: Session, team_id: int, principal: Principal) -> bool:
    if principal.is_admin:
        return True
    row = session.exec(
        select(TeamMember).where(
            TeamMember.team_id == team_id,
            TeamMember.user_email == principal.email,
        )
    ).first()
    return row is not None
