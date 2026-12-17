"""File node (SIMULATED): show where each message *would* be filed.

No Graph move/copy is performed in the demo - the plan gates real write actions
behind a later phase. This records "would move" actions for the UI.
"""
from __future__ import annotations

from typing import Any

from app.engine.context import NodeDeps, RunContext


def run_file_sim(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    if not ctx.classifications:
        ctx.log(node_id, "file", "skipped", "No classifications; nothing to file.")
        return

    parent = str(config.get("parent") or "GEMINI SORTING").strip()
    count = 0
    for mid, cls in ctx.classifications.items():
        category = cls.get("category") or "OTHER"
        target = f"{parent}/{category}" if parent else category
        ctx.actions.append({
            "type": "file",
            "simulated": True,
            "message_id": mid,
            "subject": cls.get("subject") or "",
            "detail": f"Would move to '{target}'",
        })
        count += 1
    ctx.log(node_id, "file", "ok", f"Simulated filing of {count} message(s) under '{parent}'.")
