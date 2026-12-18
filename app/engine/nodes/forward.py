"""Forward email node execution handler.

Forwards incoming email payloads to the configured target address via the
outbound email transport mechanism (Graph send_mail_as_me / forward_mail_as_me).
Includes safeguards against header injection, open-relay, and invalid addresses,
and logs detailed diagnostic errors on transport or address failure.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.engine.context import NodeDeps, RunContext
from core.graph.send import forward_mail_as_me

logger = logging.getLogger(__name__)

# Strict email regex to guard against header injection, open relays, and malformed destinations
_EMAIL_PATTERN = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$")


def validate_destination_address(address: str | None) -> tuple[bool, str]:
    """Validate recipient email address against header injection, open-relay, and formatting.

    Returns (is_valid, error_reason).
    """
    if not address or not isinstance(address, str):
        return False, "Destination address is empty or not provided."

    cleaned = address.strip()
    if not cleaned:
        return False, "Destination address is empty."

    # Guard against CRLF and null byte header injection
    if any(c in cleaned for c in "\r\n\0"):
        return False, f"Header injection attempt detected in destination address: {cleaned!r}."

    # Guard against illegal control and delimiter characters
    if any(c in cleaned for c in "<>\"'`;()\\/ \t"):
        return False, f"Destination address contains invalid or delimiter characters: {cleaned!r}."

    if not _EMAIL_PATTERN.match(cleaned):
        return False, f"Destination address is not a valid email address: {cleaned!r}."

    return True, ""


def format_forward_payload(
    msg: dict[str, Any],
    mailbox_email: str,
) -> tuple[str, str]:
    """Build forwarded subject and body payload from incoming email."""
    orig_subject = (msg.get("subject") or "(No subject)").strip()
    # Clean CRLF from subject to prevent header injection
    clean_orig_subject = re.sub(r"[\r\n\0]+", " ", orig_subject).strip()

    if not clean_orig_subject.lower().startswith(("fw:", "fwd:")):
        forward_subject = f"FW: {clean_orig_subject}"
    else:
        forward_subject = clean_orig_subject

    sender_name = str(msg.get("sender_name") or "").strip()
    sender_address = str(msg.get("sender_address") or "").strip()
    date = str(msg.get("timestamp") or "").strip()
    body = str(msg.get("body") or "").strip()

    sender_display = f"{sender_name} <{sender_address}>" if sender_name and sender_address else (sender_address or sender_name or "Unknown")

    forward_body = (
        f"---------- Forwarded message ---------\n"
        f"From: {sender_display}\n"
        f"Date: {date}\n"
        f"Subject: {clean_orig_subject}\n"
        f"To: {mailbox_email}\n\n"
        f"{body}"
    )

    return forward_subject, forward_body


def run_forward_email(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    """Execute Forward Email node: forward email payloads to target recipient."""
    raw_target = (
        config.get("targetEmail")
        or config.get("to")
        or config.get("target_email")
        or config.get("recipient")
    )
    target_str = str(raw_target).strip() if raw_target is not None else ""

    is_valid, error_reason = validate_destination_address(target_str)
    if not is_valid:
        diagnostic = (
            f"Forward Email node '{node_id}' failed: invalid destination address {raw_target!r}. "
            f"Diagnostic details: {error_reason}"
        )
        logger.error(diagnostic)
        ctx.actions.append({
            "type": "forward",
            "simulated": False,
            "target": target_str,
            "status": "error",
            "detail": diagnostic,
        })
        ctx.log(node_id, "forward_email", "error", diagnostic)
        return

    clean_target = target_str

    if not ctx.messages:
        ctx.log(node_id, "forward_email", "skipped", "No incoming messages to forward.")
        return

    if not deps.graph:
        diagnostic = f"Forward Email node '{node_id}' transport failure: Graph client is not configured."
        logger.error(diagnostic)
        ctx.actions.append({
            "type": "forward",
            "simulated": False,
            "target": clean_target,
            "status": "error",
            "detail": diagnostic,
        })
        ctx.log(node_id, "forward_email", "error", diagnostic)
        return

    success_count = 0
    failures: list[str] = []

    for mid, msg in ctx.messages.items():
        forward_subject, forward_body = format_forward_payload(msg, deps.mailbox_email)
        try:
            forward_mail_as_me(
                deps.graph,
                to=clean_target,
                subject=forward_subject,
                body_text=forward_body,
                save_to_sent_items=False,
            )
            success_count += 1
            ctx.actions.append({
                "type": "forward",
                "simulated": False,
                "message_id": mid,
                "target": clean_target,
                "subject": forward_subject,
                "status": "ok",
                "detail": f"Forwarded message '{forward_subject}' to {clean_target}",
            })
            logger.info(
                "Forward Email node %s successfully forwarded message %s to %s",
                node_id, mid, clean_target,
            )
        except Exception as exc:
            diagnostic = (
                f"Transport failure forwarding message {mid!r} to {clean_target!r} in node '{node_id}': "
                f"{type(exc).__name__}: {exc}"
            )
            logger.error(diagnostic, exc_info=True)
            failures.append(diagnostic)
            ctx.actions.append({
                "type": "forward",
                "simulated": False,
                "message_id": mid,
                "target": clean_target,
                "subject": forward_subject,
                "status": "error",
                "detail": diagnostic,
            })

    if failures:
        combined_error = f"Forwarding failure ({len(failures)}/{len(ctx.messages)} message(s) failed): " + "; ".join(failures)
        ctx.log(node_id, "forward_email", "error", combined_error)
    else:
        ctx.log(
            node_id,
            "forward_email",
            "ok",
            f"Forwarded {success_count} email payload(s) to {clean_target}.",
        )
