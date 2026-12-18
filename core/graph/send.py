"""Send mail via Microsoft Graph as the signed-in service account (/me)."""
from __future__ import annotations

import json
import logging

from core.graph.client import GraphClient, GraphHttpError

logger = logging.getLogger(__name__)


def send_mail_as_me(
    client: GraphClient,
    *,
    to: str,
    subject: str,
    body_text: str,
    save_to_sent_items: bool = False,
) -> None:
    """Send a message from the ROPC service account to ``to``.

    Requires delegated ``Mail.Send`` (admin-consented) on the Entra app.
    """
    recipient = (to or "").strip()
    if not recipient:
        raise RuntimeError("Recipient email is empty.")

    payload = {
        "message": {
            "subject": subject,
            "body": {"contentType": "Text", "content": body_text},
            "toRecipients": [{"emailAddress": {"address": recipient}}],
        },
        "saveToSentItems": save_to_sent_items,
    }
    resp = client.request("POST", "v1.0/me/sendMail", body=json.dumps(payload))
    if resp.status < 200 or resp.status >= 300:
        body = resp.data.decode("utf-8", errors="replace")
        raise GraphHttpError(resp.status, body)
    logger.info("Sent mail via Graph /me/sendMail to %s (subject=%r)", recipient, subject)


def forward_mail_as_me(
    client: GraphClient,
    *,
    to: str,
    subject: str,
    body_text: str,
    save_to_sent_items: bool = False,
) -> None:
    """Forward an email payload from the signed-in service account to ``to``.

    Enforces header injection protections on the recipient and subject.
    """
    recipient = (to or "").strip()
    if not recipient:
        raise RuntimeError("Recipient email is empty.")
    if any(c in recipient for c in "\r\n\0"):
        raise RuntimeError(f"Header injection detected in recipient address: {recipient!r}")
    if any(c in subject for c in "\r\n\0"):
        raise RuntimeError(f"Header injection detected in subject: {subject!r}")

    send_mail_as_me(
        client,
        to=recipient,
        subject=subject,
        body_text=body_text,
        save_to_sent_items=save_to_sent_items,
    )

