"""Reply node (SIMULATED): show which auto-reply *would* be sent.

No mail is sent in the demo. Records "would reply" actions for the UI.
"""
from __future__ import annotations

from typing import Any

from bs4 import BeautifulSoup

from app.engine.context import NodeDeps, RunContext

_PREVIEW_CHARS = 120


def _resolve_template(config: dict[str, Any], deps: NodeDeps) -> tuple[str, str]:
    """Return (template_name, body) from config: saved template, custom, or legacy."""
    source = str(config.get("source") or "template").strip().lower()
    if source == "custom":
        return "custom", str(config.get("body") or "").strip()

    template_id = str(config.get("templateId") or "").strip()
    if template_id and template_id in deps.reply_templates:
        tpl = deps.reply_templates[template_id]
        return tpl.get("name") or f"#{template_id}", tpl.get("body") or ""

    legacy = str(config.get("template") or "").strip()
    return legacy or "default", ""


def run_reply_sim(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    if not ctx.classifications:
        ctx.log(node_id, "reply", "skipped", "No classifications; nothing to reply to.")
        return

    name, body = _resolve_template(config, deps)
    preview = BeautifulSoup(body, "html.parser").get_text(" ", strip=True)
    if len(preview) > _PREVIEW_CHARS:
        preview = preview[:_PREVIEW_CHARS] + "…"

    count = 0
    for mid, cls in ctx.classifications.items():
        recipient = cls.get("from") or ctx.messages.get(mid, {}).get("sender_address") or ""
        detail = f"Would reply to {recipient} using template '{name}' (category: {cls.get('category')})"
        if preview:
            detail += f' - "{preview}"'
        ctx.actions.append({
            "type": "reply",
            "simulated": True,
            "message_id": mid,
            "subject": cls.get("subject") or "",
            "detail": detail,
        })
        count += 1
    ctx.log(node_id, "reply", "ok", f"Simulated {count} auto-reply(ies) with template '{name}'.")
