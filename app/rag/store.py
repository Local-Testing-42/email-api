"""RAG collection storage + similarity search.

Embeddings are stored as JSON float arrays (works on SQLite and Postgres).
When DATABASE_URL is Postgres with pgvector, production can migrate the
embedding column to Vector(dimensions) and use cosine distance in SQL -
this module keeps a stable Python API either way.
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

from sqlmodel import Session, select

from app.models import RagChunk, RagCollection


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return s or "collection"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return -1.0
    return dot / (na * nb)


def get_or_create_collection(
    session: Session,
    *,
    mailbox_id: int,
    key: str,
    name: str | None = None,
    owner_email: str = "",
    embedding_model: str = "",
    dimensions: int = 0,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
) -> RagCollection:
    key = _slugify(key)
    existing = session.exec(
        select(RagCollection).where(
            RagCollection.mailbox_id == mailbox_id,
            RagCollection.key == key,
        )
    ).first()
    if existing:
        if embedding_model:
            existing.embedding_model = embedding_model
        if dimensions:
            existing.dimensions = dimensions
        existing.chunk_size = chunk_size
        existing.chunk_overlap = chunk_overlap
        existing.updated_at = datetime.utcnow()
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing
    row = RagCollection(
        key=key,
        name=(name or key).strip() or key,
        mailbox_id=mailbox_id,
        owner_email=owner_email.strip().lower(),
        embedding_model=embedding_model,
        dimensions=dimensions,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def upsert_chunks(
    session: Session,
    collection: RagCollection,
    chunks: list[dict[str, Any]],
) -> int:
    """Upsert chunks. Each item: message_id, folder, chunk_index, content, embedding, metadata?"""
    count = 0
    for item in chunks:
        mid = str(item.get("message_id") or "")
        idx = int(item.get("chunk_index") or 0)
        existing = session.exec(
            select(RagChunk).where(
                RagChunk.collection_id == collection.id,
                RagChunk.message_id == mid,
                RagChunk.chunk_index == idx,
            )
        ).first()
        emb = item.get("embedding") or []
        meta = item.get("metadata") or {}
        if existing:
            existing.content = str(item.get("content") or "")
            existing.folder = str(item.get("folder") or "")
            existing.embedding = list(emb)
            existing.metadata_json = dict(meta)
            session.add(existing)
        else:
            session.add(
                RagChunk(
                    collection_id=collection.id,
                    message_id=mid,
                    folder=str(item.get("folder") or ""),
                    chunk_index=idx,
                    content=str(item.get("content") or ""),
                    metadata_json=dict(meta),
                    embedding=list(emb),
                )
            )
        count += 1
    collection.updated_at = datetime.utcnow()
    if chunks and chunks[0].get("embedding"):
        collection.dimensions = len(chunks[0]["embedding"])
    session.add(collection)
    session.commit()
    return count


def chunk_count(session: Session, collection_id: int) -> int:
    rows = session.exec(select(RagChunk).where(RagChunk.collection_id == collection_id)).all()
    return len(rows)


def similarity_search(
    session: Session,
    collection_id: int,
    query_vector: list[float],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    rows = session.exec(select(RagChunk).where(RagChunk.collection_id == collection_id)).all()
    scored: list[tuple[float, RagChunk]] = []
    for row in rows:
        emb = row.embedding or []
        if not emb:
            continue
        scored.append((_cosine(query_vector, emb), row))
    scored.sort(key=lambda t: t[0], reverse=True)
    out: list[dict[str, Any]] = []
    for score, row in scored[: max(1, top_k)]:
        out.append({
            "id": row.id,
            "message_id": row.message_id,
            "folder": row.folder,
            "chunk_index": row.chunk_index,
            "content": row.content,
            "metadata": row.metadata_json or {},
            "score": score,
        })
    return out


def delete_collection(session: Session, collection: RagCollection) -> None:
    chunks = session.exec(select(RagChunk).where(RagChunk.collection_id == collection.id)).all()
    for c in chunks:
        session.delete(c)
    session.delete(collection)
    session.commit()
