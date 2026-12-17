"""Pluggable tool registry for the AI hub."""
from __future__ import annotations

import json
from typing import Any, Callable

from core.graph.mailbox import fetch_folder_messages, resolve_inbox_folder_path
from app.engine.context import NodeDeps, RunContext

ToolHandler = Callable[[dict[str, Any], RunContext, NodeDeps], str]


def _mailbox_search(args: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> str:
    query = str(args.get("query") or "").strip().lower()
    folder = str(args.get("folder") or "Inbox").strip() or "Inbox"
    limit = max(1, min(int(args.get("limit") or 10), 25))
    hits: list[dict[str, Any]] = []

    pool = ctx.messages
    if not pool:
        try:
            folder_id = resolve_inbox_folder_path(deps.graph, deps.user_id, folder)
            pool = fetch_folder_messages(
                deps.graph, deps.user_id, folder_id, max_messages=limit * 2, newest_first=True
            )
        except Exception as e:  # noqa: BLE001
            return json.dumps({"error": str(e)})

    for mid, row in pool.items():
        blob = " ".join([
            str(row.get("subject") or ""),
            str(row.get("sender_address") or ""),
            str(row.get("body") or row.get("bodyPreview") or ""),
        ]).lower()
        if query and query not in blob:
            continue
        hits.append({
            "id": mid,
            "subject": row.get("subject") or "",
            "from": row.get("sender_name") or row.get("sender_address") or "",
        })
        if len(hits) >= limit:
            break
    return json.dumps({"matches": hits, "count": len(hits)})


def _get_message(args: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> str:
    mid = str(args.get("message_id") or "").strip()
    if not mid:
        return json.dumps({"error": "message_id required"})
    row = ctx.messages.get(mid)
    if not row:
        return json.dumps({"error": f"message {mid} not in current run context"})
    return json.dumps({
        "id": mid,
        "subject": row.get("subject") or "",
        "from": row.get("sender_name") or row.get("sender_address") or "",
        "body": (row.get("body") or row.get("bodyPreview") or "")[:4000],
    })


def _list_folders(args: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> str:
    try:
        data = deps.graph.request_json(
            "GET",
            f"v1.0/users/{deps.user_id}/mailFolders"
            "?$select=id,displayName,totalItemCount,unreadItemCount&$top=50",
        )
        folders = data.get("value") or []
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": str(e)})
    out = []
    for f in folders:
        out.append({
            "id": f.get("id"),
            "name": f.get("displayName"),
            "total": f.get("totalItemCount"),
            "unread": f.get("unreadItemCount"),
        })
    return json.dumps({"folders": out})


TOOL_DEFS: dict[str, dict[str, Any]] = {
    "tool_mailbox_search": {
        "name": "mailbox_search",
        "description": "Search mailbox messages by keyword in subject/from/body.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword to search for"},
                "folder": {"type": "string", "description": "Folder name, default Inbox"},
                "limit": {"type": "integer", "description": "Max results (1-25)"},
            },
            "required": ["query"],
        },
        "handler": _mailbox_search,
    },
    "tool_get_message": {
        "name": "get_message",
        "description": "Get a single message body by id from the current run context.",
        "parameters": {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
            },
            "required": ["message_id"],
        },
        "handler": _get_message,
    },
    "tool_list_folders": {
        "name": "list_folders",
        "description": "List mail folders in the connected mailbox.",
        "parameters": {
            "type": "object",
            "properties": {},
        },
        "handler": _list_folders,
    },
}


def openai_tool_schema(node_type: str) -> dict[str, Any] | None:
    spec = TOOL_DEFS.get(node_type)
    if not spec:
        return None
    return {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        },
    }


def run_tool(name: str, args: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> str:
    for spec in TOOL_DEFS.values():
        if spec["name"] == name:
            handler: ToolHandler = spec["handler"]
            return handler(args, ctx, deps)
    return json.dumps({"error": f"Unknown tool {name}"})


def resource_node_runner(node_type: str):
    def _run(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
        ctx.log(node_id, node_type, "ok", f"Resource ready ({node_type}).")
    return _run
