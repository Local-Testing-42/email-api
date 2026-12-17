"""Summarize node: build a concise, mobile-friendly daily digest (real OWUI call)."""
from __future__ import annotations

import json
import logging
from typing import Any

from app.engine.context import NodeDeps, RunContext

logger = logging.getLogger(__name__)

_DIGEST_BODY_CHARS = 1500

_DIGEST_RULES = """
You are building a DAILY DIGEST of a support mailbox, optimized for reading on a phone.

Write concise Markdown:
- A one-line overview (how many messages, notable themes).
- Group related messages into short, topic-level sections with a bold heading.
- For lengthy threads, condense to 1-2 sentences capturing the ask and status.
- Prefer bullet points; keep it skimmable. No preamble, no sign-off.
""".strip()


def _digest_input(ctx: RunContext) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mid, row in ctx.messages.items():
        cls = ctx.classifications.get(mid) or {}
        rows.append({
            "subject": row.get("subject") or "",
            "from": row.get("sender_name") or row.get("sender_address") or "",
            "received_at": row.get("timestamp") or "",
            "category": cls.get("category") or "",
            "body": (row.get("body") or "")[:_DIGEST_BODY_CHARS],
        })
    return rows


def run_summarize(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    if not ctx.messages:
        ctx.log(node_id, "summarize", "skipped", "No messages to summarize.")
        return

    payload = json.dumps(_digest_input(ctx), indent=2)
    prompt = f"{_DIGEST_RULES}\n\nMessages (JSON):\n{payload}"
    try:
        ctx.digest = deps.owui.chat_model(deps.model, prompt).strip()
        ctx.log(node_id, "summarize", "ok", f"Built digest from {len(ctx.messages)} message(s).")
    except Exception as e:  # noqa: BLE001
        logger.warning("summarize failed: %s", e)
        ctx.digest = None
        ctx.log(node_id, "summarize", "error", f"Digest failed: {e}")
