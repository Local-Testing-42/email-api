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
