"""Helpers for linking users to one or more integrated mailboxes."""
from __future__ import annotations

from sqlmodel import Session, select

from app.auth import Principal
from app.models import Mailbox, UserMailbox


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _serialize_mailbox(mb: Mailbox) -> dict:
    return {
        "id": mb.id,
        "email": mb.email,
        "display_name": mb.display_name,
        "integrated": mb.integrated,
        "tenant_id": mb.tenant_id,
    }


def _find_mailbox_by_email(session: Session, email: str) -> Mailbox | None:
    target = _normalize_email(email)
    for mb in session.exec(select(Mailbox)).all():
        if _normalize_email(mb.email) == target:
            return mb
    return None


def dedupe_user_mailbox_links(session: Session, user_email: str) -> None:
    """Remove duplicate links (same mailbox id or same mailbox email)."""
    links = list(
        session.exec(select(UserMailbox).where(UserMailbox.user_email == user_email)).all()
    )
    seen_mailbox_ids: set[int] = set()
    seen_emails: set[str] = set()
    changed = False

    for link in links:
        mb = session.get(Mailbox, link.mailbox_id)
        if not mb:
            session.delete(link)
            changed = True
            continue

        email_key = _normalize_email(mb.email)
        if link.mailbox_id in seen_mailbox_ids or email_key in seen_emails:
            session.delete(link)
            changed = True
            continue

        seen_mailbox_ids.add(link.mailbox_id)
        seen_emails.add(email_key)

    if changed:
        session.commit()


def _linked_mailboxes_for_user(session: Session, user_email: str) -> list[Mailbox]:
    """Mailboxes with an explicit UserMailbox row for this user (no auto-link)."""
    dedupe_user_mailbox_links(session, user_email)
    rows = list(
        session.exec(
            select(Mailbox)
            .join(UserMailbox, UserMailbox.mailbox_id == Mailbox.id)
            .where(UserMailbox.user_email == user_email)
            .order_by(Mailbox.email)
        ).all()
    )

    by_id: dict[int, Mailbox] = {}
    by_email: dict[str, Mailbox] = {}
    for mb in rows:
        if mb.id is None:
            continue
        email_key = _normalize_email(mb.email)
        if mb.id in by_id or email_key in by_email:
            continue
        by_id[mb.id] = mb
        by_email[email_key] = mb

    return sorted(by_email.values(), key=lambda m: _normalize_email(m.email))


def all_mailboxes(session: Session) -> list[Mailbox]:
    rows = list(session.exec(select(Mailbox).order_by(Mailbox.email)).all())
    by_email: dict[str, Mailbox] = {}
    for mb in rows:
        if mb.id is None:
            continue
        email_key = _normalize_email(mb.email)
        if email_key not in by_email:
            by_email[email_key] = mb
    return sorted(by_email.values(), key=lambda m: _normalize_email(m.email))


def user_mailboxes(session: Session, principal: Principal) -> list[Mailbox]:
    return _linked_mailboxes_for_user(session, principal.email)


def user_mailbox_ids(session: Session, principal: Principal) -> set[int]:
    return {mb.id for mb in user_mailboxes(session, principal) if mb.id is not None}


def get_user_mailbox(
    session: Session, principal: Principal, mailbox_id: int
) -> Mailbox | None:
    if principal.is_admin:
        return session.get(Mailbox, mailbox_id)
    link = session.exec(
        select(UserMailbox).where(
            UserMailbox.user_email == principal.email,
            UserMailbox.mailbox_id == mailbox_id,
        )
    ).first()
    if not link:
        return None
    return session.get(Mailbox, mailbox_id)


def get_user_mailbox_by_email(
    session: Session, principal: Principal, email: str
) -> Mailbox | None:
    """True only when this user has an explicit UserMailbox link (not registry presence)."""
    target = _normalize_email(email)
    for mb in _linked_mailboxes_for_user(session, principal.email):
        if _normalize_email(mb.email) == target:
            return mb
    return None


def add_user_mailbox(session: Session, principal: Principal, email: str) -> Mailbox:
    target = _normalize_email(email)
    if not target:
        raise ValueError("Mailbox email is required.")

    existing = get_user_mailbox_by_email(session, principal, target)
    if existing:
        return existing

    mb = _find_mailbox_by_email(session, target)
    if not mb or not mb.integrated:
        raise LookupError(
            f"Mailbox {target!r} is not integrated. Contact your admin to connect it first."
        )

    session.add(UserMailbox(user_email=principal.email, mailbox_id=mb.id))
    session.commit()
    return mb


def remove_user_mailbox(session: Session, principal: Principal, mailbox_id: int) -> None:
    links = list(
        session.exec(
            select(UserMailbox).where(
                UserMailbox.user_email == principal.email,
                UserMailbox.mailbox_id == mailbox_id,
            )
        ).all()
    )
    if not links:
        raise LookupError("Inbox is not linked to your account.")
    for link in links:
        session.delete(link)
    session.commit()
