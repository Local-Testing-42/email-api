"""Seed the database: CCAIS template gallery + teams.

Idempotent - safe to run on every startup. Mailboxes are linked by users in the app.
"""
from __future__ import annotations

import logging

from sqlmodel import Session, select

from core.templates import SEED_TEMPLATES
from app.db import engine
from app.models import Team, Template, Tenant, UserMailbox

logger = logging.getLogger(__name__)

DEMO_TENANT_NAME = "Demo Tenant"

DEMO_TEAMS = [
    {"key": "team-finance", "name": "Finance", "description": "Finance team shared flows"},
    {"key": "team-ops", "name": "Operations", "description": "Ops team shared flows"},
    {"key": "team-support", "name": "Support", "description": "Support team shared flows"},
    {"key": "platform-admins", "name": "Platform Admins", "description": "Platform administrators"},
]


def seed() -> None:
    with Session(engine) as session:
        _seed_templates(session)
        _ensure_demo_tenant(session)
        _seed_teams(session)
        _dedupe_all_user_mailbox_links(session)
        session.commit()


def _seed_templates(session: Session) -> None:
    keep_keys = {tpl["key"] for tpl in SEED_TEMPLATES}
    for tpl in SEED_TEMPLATES:
        existing = session.exec(select(Template).where(Template.key == tpl["key"])).first()
        if existing:
            existing.name = tpl["name"]
            existing.description = tpl["description"]
            existing.document = tpl["flow"]
            session.add(existing)
        else:
            session.add(Template(
                key=tpl["key"], name=tpl["name"],
                description=tpl["description"], document=tpl["flow"],
            ))
    stale = session.exec(select(Template).where(~Template.key.in_(keep_keys))).all()
    for row in stale:
        session.delete(row)


def _ensure_demo_tenant(session: Session) -> None:
    tenant = session.exec(select(Tenant).where(Tenant.name == DEMO_TENANT_NAME)).first()
    if not tenant:
        session.add(Tenant(name=DEMO_TENANT_NAME))
        session.flush()


def _seed_teams(session: Session) -> None:
    for t in DEMO_TEAMS:
        existing = session.exec(select(Team).where(Team.key == t["key"])).first()
        if existing:
            existing.name = t["name"]
            existing.description = t["description"]
            session.add(existing)
        else:
            session.add(Team(key=t["key"], name=t["name"], description=t["description"]))


def _dedupe_all_user_mailbox_links(session: Session) -> None:
    from app.mailbox_access import dedupe_user_mailbox_links

    user_emails = session.exec(select(UserMailbox.user_email).distinct()).all()
    for email in user_emails:
        dedupe_user_mailbox_links(session, email)
