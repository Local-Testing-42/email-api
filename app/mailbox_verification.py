"""Prove a user can read a mailbox before linking it to their account.

Issues a short-lived code, emails it to the target inbox via the Graph service
account (Mail.Send), and rejects link attempts after expiry or too many tries.
"""
from __future__ import annotations

import hmac
import logging
import secrets
from datetime import datetime, timedelta

from sqlmodel import Session, select

from core.graph.client import GraphClient
from core.graph.send import send_mail_as_me
from app.models import MailboxVerification

logger = logging.getLogger(__name__)

CODE_TTL = timedelta(minutes=10)
MAX_ATTEMPTS = 5


def _norm(email: str) -> str:
    return email.strip().lower()


def _now() -> datetime:
    return datetime.utcnow()


def send_verification_code(
    session: Session,
    client: GraphClient,
    user_email: str,
    mailbox_email: str,
) -> dict:
    """Email a fresh code to ``mailbox_email`` and persist it until ``CODE_TTL``.

    Returns ``{"email", "sent", "expires_in_seconds"}``.
    """
    user = _norm(user_email)
    mailbox = _norm(mailbox_email)
    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = _now() + CODE_TTL
    ttl_seconds = int(CODE_TTL.total_seconds())

    subject = "Your CCAIS Email Platform verification code"
    body = (
        f"Your verification code is: {code}\n\n"
        f"Enter this code in the Email Platform to link {mailbox} to your account "
        f"({user}).\n\n"
        f"This code expires in {ttl_seconds // 60} minutes and can only be used once.\n"
        f"If you did not request this, you can ignore this message.\n"
    )

    send_mail_as_me(client, to=mailbox, subject=subject, body_text=body)

    existing = session.exec(
        select(MailboxVerification).where(
            MailboxVerification.user_email == user,
            MailboxVerification.mailbox_email == mailbox,
        )
    ).first()
    if existing:
        existing.code = code
        existing.expires_at = expires_at
        existing.attempts = 0
        existing.created_at = _now()
        session.add(existing)
    else:
        session.add(
            MailboxVerification(
                user_email=user,
                mailbox_email=mailbox,
                code=code,
                expires_at=expires_at,
            )
        )
    session.commit()

    logger.info(
        "Emailed mailbox verification code to %s for user %s (expires in %ss)",
        mailbox,
        user,
        ttl_seconds,
    )
    return {"email": mailbox, "sent": True, "expires_in_seconds": ttl_seconds}


def consume_verification_code(
    session: Session, user_email: str, mailbox_email: str, code: str
) -> str | None:
    """Return an error message, or None when the code is valid (single use)."""
    user = _norm(user_email)
    mailbox = _norm(mailbox_email)

    pending = session.exec(
        select(MailboxVerification).where(
            MailboxVerification.user_email == user,
            MailboxVerification.mailbox_email == mailbox,
        )
    ).first()
    if not pending:
        return "No verification code was requested for this inbox. Send a code first."

    if _now() > pending.expires_at:
        session.delete(pending)
        session.commit()
        return "The verification code expired. Send a new one."

    pending.attempts += 1
    session.add(pending)
    session.commit()

    if pending.attempts > MAX_ATTEMPTS:
        session.delete(pending)
        session.commit()
        return "Too many attempts. Send a new code."

    if not hmac.compare_digest(pending.code, (code or "").strip()):
        return "That code doesn't match the one we sent to the inbox."

    session.delete(pending)
    session.commit()
    return None
