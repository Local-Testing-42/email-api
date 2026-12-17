"""Trigger node: pull messages from a mailbox folder (read-only Graph)."""
from __future__ import annotations

from typing import Any

from core.graph.mailbox import fetch_folder_messages, resolve_inbox_folder_path
from app.engine.context import NodeDeps, RunContext


def run_trigger(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    folder = str(config.get("folder") or "Inbox").strip() or "Inbox"
    requested = int(config.get("maxMessages") or deps.max_messages)
    cap = max(1, min(requested, deps.max_messages))

    folder_id = resolve_inbox_folder_path(deps.graph, deps.user_id, folder)
    messages = fetch_folder_messages(
        deps.graph, deps.user_id, folder_id, max_messages=cap, newest_first=True
    )
    ctx.messages = messages
    ctx.log(
        node_id, "trigger", "ok",
        f"Loaded {len(messages)} message(s) from '{folder}' (cap {cap}).",
    )
