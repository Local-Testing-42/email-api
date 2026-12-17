"""Embed-inbox node: chunk + embed + upsert into a persistent RAG collection."""
from __future__ import annotations

import logging
from typing import Any

from core.graph.mailbox import fetch_folder_messages, resolve_inbox_folder_path
from app.engine.context import NodeDeps, RunContext
from app.rag.chunking import chunk_text
from app.rag.store import get_or_create_collection, upsert_chunks

logger = logging.getLogger(__name__)


def _message_text(row: dict[str, Any]) -> str:
    subject = (row.get("subject") or "").strip()
    body = (row.get("body") or row.get("bodyPreview") or "").strip()
    if subject and body:
        return f"{subject}\n\n{body}"
    return subject or body


def _simulate(
    node_id: str,
    config: dict[str, Any],
    ctx: RunContext,
    deps: NodeDeps,
    messages: dict[str, dict[str, Any]],
    folder: str,
    collection_key: str,
    chunk_size: int,
    overlap: int,
) -> None:
    total_chunks = 0
    for mid, row in messages.items():
        pieces = chunk_text(_message_text(row), chunk_size, overlap)
        total_chunks += max(1, len(pieces))
        ctx.actions.append({
            "type": "embed_rag",
            "simulated": True,
            "message_id": mid,
            "subject": row.get("subject") or "",
            "detail": f"Would embed {len(pieces) or 1} chunk(s) into '{collection_key}'",
        })

    collection_id = None
    if deps.db is not None and deps.mailbox_id is not None:
        try:
            col = get_or_create_collection(
                deps.db,
                mailbox_id=deps.mailbox_id,
                key=collection_key,
                name=collection_key,
                owner_email=deps.owner_email or "",
                embedding_model=deps.litellm_embedding_model or "",
                chunk_size=chunk_size,
                chunk_overlap=overlap,
            )
            collection_id = col.id
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not register collection row: %s", e)

    ctx.rag_index = {
        "collection": collection_key,
        "collection_id": collection_id,
        "mailbox": deps.mailbox_email,
        "folder": folder,
        "message_count": len(messages),
        "chunk_count": total_chunks,
        "chunk_size": chunk_size,
        "simulated": True,
    }
    ctx.log(
        node_id,
        "embed_rag",
        "ok",
        f"Simulated embedding of {len(messages)} message(s) "
        f"({total_chunks} chunk(s)) into '{collection_key}'.",
    )


def run_embed_rag(node_id: str, config: dict[str, Any], ctx: RunContext, deps: NodeDeps) -> None:
    folder = str(config.get("folder") or "Inbox").strip() or "Inbox"
    collection_key = str(config.get("collectionName") or "").strip() or f"{deps.mailbox_email}-inbox"
    chunk_size = int(config.get("chunkSize") or 512)
    overlap = int(config.get("chunkOverlap") or 64)
    source = str(config.get("source") or "inbox").strip().lower()

    messages = ctx.messages
    if source == "inbox" or not messages:
        requested = int(config.get("maxMessages") or deps.max_messages)
        cap = max(1, min(requested, deps.max_messages))
        folder_id = resolve_inbox_folder_path(deps.graph, deps.user_id, folder)
        messages = fetch_folder_messages(
            deps.graph, deps.user_id, folder_id, max_messages=cap, newest_first=True
        )

    if not messages:
        ctx.log(node_id, "embed_rag", "skipped", "No messages to embed.")
        return

    can_embed = (
        deps.litellm is not None
        and deps.db is not None
        and deps.mailbox_id is not None
        and bool(deps.litellm_embedding_model)
    )
    if not can_embed:
        _simulate(
            node_id, config, ctx, deps, messages, folder, collection_key, chunk_size, overlap
        )
        return

    assert deps.db is not None and deps.mailbox_id is not None and deps.litellm is not None

    col = get_or_create_collection(
        deps.db,
        mailbox_id=deps.mailbox_id,
        key=collection_key,
        name=str(config.get("collectionLabel") or collection_key),
        owner_email=deps.owner_email or "",
        embedding_model=deps.litellm_embedding_model,
        chunk_size=chunk_size,
        chunk_overlap=overlap,
    )

    pending: list[dict[str, Any]] = []
    texts: list[str] = []
    for mid, row in messages.items():
        pieces = chunk_text(_message_text(row), chunk_size, overlap)
        for i, piece in enumerate(pieces):
            texts.append(piece)
            pending.append({
                "message_id": mid,
                "folder": folder,
                "chunk_index": i,
                "content": piece,
                "metadata": {"subject": row.get("subject") or ""},
            })

    try:
        vectors = deps.litellm.embed(deps.litellm_embedding_model, texts)
    except Exception as e:  # noqa: BLE001
        logger.warning("embed_rag failed, falling back to sim: %s", e)
        _simulate(
            node_id, config, ctx, deps, messages, folder, collection_key, chunk_size, overlap
        )
        return

    if len(vectors) != len(pending):
        ctx.log(node_id, "embed_rag", "error", "Embedding count mismatch from LiteLLM.")
        return

    for item, vec in zip(pending, vectors):
        item["embedding"] = vec

    upsert_chunks(deps.db, col, pending)
    for item in pending[:20]:
        ctx.actions.append({
            "type": "embed_rag",
            "simulated": False,
            "message_id": item["message_id"],
            "subject": (item.get("metadata") or {}).get("subject") or "",
            "detail": f"Embedded chunk {item['chunk_index']} into '{col.key}'",
        })

    ctx.rag_index = {
        "collection": col.key,
        "collection_id": col.id,
        "mailbox": deps.mailbox_email,
        "folder": folder,
        "message_count": len(messages),
        "chunk_count": len(pending),
        "chunk_size": chunk_size,
        "embedding_model": deps.litellm_embedding_model,
        "simulated": False,
    }
    ctx.log(
        node_id,
        "embed_rag",
        "ok",
        f"Embedded {len(messages)} message(s) ({len(pending)} chunk(s)) into '{col.key}'.",
    )


# Back-compat import name used by older interpreter refs
run_embed_rag_sim = run_embed_rag
