"""AI hub node: multi-binding model + RAG retrieve + optional tools."""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlmodel import select

from app.engine.context import NodeDeps, RunContext
from app.engine.tools.registry import openai_tool_schema, run_tool
from app.models import RagCollection
from app.rag.store import similarity_search
from core.litellm.client import add_usage, normalize_usage

logger = logging.getLogger(__name__)

_CONTEXT_BODY_CHARS = 1500
_MAX_TOOL_ROUNDS = 4


def _messages_context(ctx: RunContext) -> str:
    rows: list[dict[str, Any]] = []
    for mid, row in ctx.messages.items():
        cls = ctx.classifications.get(mid) or {}
        rows.append({
            "subject": row.get("subject") or "",
            "from": row.get("sender_name") or row.get("sender_address") or "",
            "received_at": row.get("timestamp") or "",
            "category": cls.get("category") or "",
            "body": (row.get("body") or "")[:_CONTEXT_BODY_CHARS],
        })
    return json.dumps(rows, indent=2)


def _resolve_model(config: dict[str, Any], deps: NodeDeps) -> str:
    bindings = deps.bindings or {}
    wired = bindings.get("model")
    if isinstance(wired, dict):
        m = str(wired.get("model") or "").strip()
        if m:
            return m
    return str(config.get("model") or "").strip() or deps.litellm_default_model


def _parse_id(value: Any) -> int | None:
    if value in (None, "", "none"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _resolve_collection_ids(config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> list[int]:
    ids: list[int] = []
    seen: set[int] = set()

    def add(value: Any) -> None:
        cid = _parse_id(value)
        if cid is not None and cid not in seen:
            seen.add(cid)
            ids.append(cid)

    raw_ids = config.get("collectionIds")
    if isinstance(raw_ids, list):
        for item in raw_ids:
            add(item)
    elif raw_ids not in (None, ""):
        add(raw_ids)

    if not ids:
        add(config.get("collectionId"))

    if not ids:
        bindings = deps.bindings or {}
        wired = bindings.get("rag")
        if isinstance(wired, dict):
            add(wired.get("collection_id"))
            if not ids:
                key = str(wired.get("collection") or wired.get("collectionName") or "").strip()
                if key and deps.db is not None and deps.mailbox_id is not None:
                    row = deps.db.exec(
                        select(RagCollection).where(
                            RagCollection.mailbox_id == deps.mailbox_id,
                            RagCollection.key == key,
                        )
                    ).first()
                    if row:
                        add(row.id)

    if not ids and ctx.rag_index and ctx.rag_index.get("collection_id") is not None:
        add(ctx.rag_index.get("collection_id"))

    return ids[:2]


def _resolve_tools(config: dict[str, Any], deps: NodeDeps) -> list[str]:
    enable = str(config.get("enableTools") or "yes").strip().lower()
    if enable in ("no", "false", "0"):
        return []
    bindings = deps.bindings or {}
    wired = bindings.get("tools") or []
    types: list[str] = []
    if isinstance(wired, list):
        for item in wired:
            if isinstance(item, dict) and item.get("type"):
                types.append(str(item["type"]))
            elif isinstance(item, str):
                types.append(item)
    return types


def _rag_context(collection_ids: list[int], prompt: str, config: dict[str, Any], deps: NodeDeps) -> str:
    if not collection_ids or deps.db is None or deps.litellm is None or not deps.litellm_embedding_model:
        return ""
    top_k = max(1, min(int(config.get("topK") or 5), 20))
    try:
        vectors = deps.litellm.embed(deps.litellm_embedding_model, [prompt])
    except Exception as e:  # noqa: BLE001
        logger.warning("RAG query embed failed: %s", e)
        return ""
    if not vectors or not vectors[0]:
        return ""

    hits: list[dict[str, Any]] = []
    for collection_id in collection_ids:
        for h in similarity_search(deps.db, collection_id, vectors[0], top_k=top_k):
            hits.append({**h, "collection_id": collection_id})
    if not hits:
        return ""
    hits.sort(key=lambda h: float(h.get("score") or 0), reverse=True)
    hits = hits[:top_k]
    lines = []
    for h in hits:
        lines.append(
            f"[score={h['score']:.3f} collection={h.get('collection_id')} msg={h['message_id']}]\n{h['content']}"
        )
    return "Retrieved RAG chunks:\n" + "\n\n---\n\n".join(lines)


def _usage_detail(usage: dict[str, Any]) -> str:
    total = int(usage.get("total_tokens") or 0)
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    detail = f"{total} tokens (prompt={prompt}, completion={completion})"
    if usage.get("cost") is not None:
        detail += f", cost={usage['cost']}"
    return detail


def run_ai(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    if deps.litellm is None:
        ctx.log(node_id, "ai", "error", "LiteLLM is not configured (set LITELLM_* in .env).")
        return

    model = _resolve_model(config, deps)
    if not model:
        ctx.log(node_id, "ai", "error", "No model selected (wire llm_model or set dropdown).")
        return

    prompt = str(config.get("prompt") or "").strip()
    if not prompt:
        ctx.log(node_id, "ai", "skipped", "No prompt configured.")
        return

    system_prompt = str(config.get("systemPrompt") or "").strip()
    use_messages = str(config.get("includeMessages") or "yes").strip().lower() not in ("no", "false", "0")
    bindings = deps.bindings or {}
    if bindings.get("messages") is False:
        use_messages = False

    context_parts: list[str] = []
    collection_ids = _resolve_collection_ids(config, ctx, deps)
    if collection_ids:
        rag_block = _rag_context(collection_ids, prompt, config, deps)
        if rag_block:
            context_parts.append(rag_block)

    if use_messages and ctx.messages:
        context_parts.append(f"Mailbox messages (JSON):\n{_messages_context(ctx)}")
    elif str(config.get("contextSource") or "").strip().lower() == "digest" and ctx.digest:
        context_parts.append(f"Daily digest:\n{ctx.digest}")

    user_content = prompt
    if context_parts:
        user_content = prompt + "\n\n" + "\n\n".join(context_parts)

    messages: list[dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})

    tool_types = _resolve_tools(config, deps)
    tools = []
    for t in tool_types:
        schema = openai_tool_schema(t)
        if schema:
            tools.append(schema)

    usage = normalize_usage(None)
    try:
        if not tools:
            response, usage = deps.litellm.chat_text_usage(model, messages)
            response = response.strip()
        else:
            response, usage = _tool_loop(node_id, model, messages, tools, ctx, deps)
    except Exception as e:  # noqa: BLE001
        logger.warning("ai hub failed: %s", e)
        ctx.log(node_id, "ai", "error", f"AI failed: {e}")
        return

    ctx.chat_responses.append({
        "node": node_id,
        "model": model,
        "prompt": prompt,
        "response": response,
        "collection_ids": collection_ids,
        "tools": tool_types,
        "usage": usage,
    })
    ctx.log(
        node_id,
        "ai",
        "ok",
        f"Got response from '{model}' ({len(response)} chars, {_usage_detail(usage)})"
        + (f", rag={collection_ids}" if collection_ids else "")
        + (f", tools={len(tool_types)}" if tool_types else "")
        + ".",
    )


def _tool_loop(
    node_id: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    ctx: RunContext,
    deps: NodeDeps,
) -> tuple[str, dict[str, Any]]:
    assert deps.litellm is not None
    usage = normalize_usage(None)
    for _ in range(_MAX_TOOL_ROUNDS):
        result = deps.litellm.chat(model, messages, tools=tools, tool_choice="auto")
        msg = result.get("message") or {}
        usage = add_usage(usage, result.get("usage"))
        tool_calls = msg.get("tool_calls") or []
        content = (msg.get("content") or "").strip()
        if not tool_calls:
            return content, usage
        messages.append({
            "role": "assistant",
            "content": msg.get("content"),
            "tool_calls": tool_calls,
        })
        for call in tool_calls:
            fn = (call.get("function") or {})
            name = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}
            tool_result = run_tool(name, args, ctx, deps)
            ctx.tool_invocations.append({
                "node": node_id,
                "tool": name,
                "args": args,
                "result_preview": tool_result[:500],
            })
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": tool_result,
            })
    text, final_usage = deps.litellm.chat_text_usage(model, messages)
    return text.strip(), add_usage(usage, final_usage)


def run_chat_bot(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    """Alias: legacy chat_bot nodes run through the AI hub."""
    cfg = dict(config)
    if "includeMessages" not in cfg:
        src = str(cfg.get("contextSource") or "messages").strip().lower()
        cfg["includeMessages"] = "yes" if src == "messages" else "no"
        if src == "digest":
            cfg["contextSource"] = "digest"
    run_ai(node_id, cfg, ctx, deps)
