"""RAG collection CRUD for the management UI and node pickers."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import Principal, current_principal
from app.db import get_session
from app.mailbox_access import user_mailbox_ids
from app.models import Mailbox, RagCollection
from app.rag.store import chunk_count, delete_collection

router = APIRouter(prefix="/api/rag", tags=["rag"])


def _serialize(session: Session, col: RagCollection, mailbox_email: str) -> dict:
    return {
        "id": col.id,
        "key": col.key,
        "name": col.name,
        "description": col.description,
        "mailbox_id": col.mailbox_id,
        "mailbox_email": mailbox_email,
        "owner_email": col.owner_email,
        "embedding_model": col.embedding_model,
        "dimensions": col.dimensions,
        "chunk_size": col.chunk_size,
        "chunk_overlap": col.chunk_overlap,
        "chunk_count": chunk_count(session, col.id) if col.id else 0,
        "created_at": col.created_at.isoformat(),
        "updated_at": col.updated_at.isoformat(),
    }


def _accessible(session: Session, principal: Principal) -> list[RagCollection]:
    if principal.is_admin:
        return list(session.exec(select(RagCollection).order_by(RagCollection.updated_at.desc())).all())
    allowed = user_mailbox_ids(session, principal)
    if not allowed:
        return []
    return list(
        session.exec(
            select(RagCollection)
            .where(RagCollection.mailbox_id.in_(allowed))
            .order_by(RagCollection.updated_at.desc())
        ).all()
    )


@router.get("/collections")
def list_collections(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> list[dict]:
    mailboxes = {m.id: m.email for m in session.exec(select(Mailbox)).all()}
    return [_serialize(session, c, mailboxes.get(c.mailbox_id, "")) for c in _accessible(session, principal)]


@router.get("/collections/{collection_id}")
def get_collection(
    collection_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> dict:
    col = session.get(RagCollection, collection_id)
    if not col:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
    if not principal.is_admin and col.mailbox_id not in user_mailbox_ids(session, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your collection")
    mailbox = session.get(Mailbox, col.mailbox_id)
    return _serialize(session, col, mailbox.email if mailbox else "")


@router.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_collection(
    collection_id: int,
    principal: Principal = Depends(current_principal),
    session: Session = Depends(get_session),
) -> None:
    col = session.get(RagCollection, collection_id)
    if not col:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
    if not principal.is_admin:
        if col.mailbox_id not in user_mailbox_ids(session, principal):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your collection")
        if col.owner_email and col.owner_email != principal.email:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can delete this collection")
    delete_collection(session, col)
