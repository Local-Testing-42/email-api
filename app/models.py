"""SQLModel tables for the platform.

Registry: Tenant -> Mailbox -> Flow, plus Template (gallery), Run history,
and Team / TeamMember / TeamFlow for group-based sharing.

Schema changes go through Alembic (see alembic/). JSON columns use JSONB on
Postgres and JSON on SQLite.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

JsonType = JSON().with_variant(JSONB(), "postgresql")


def _now() -> datetime:
    return datetime.utcnow()


class Tenant(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    created_at: datetime = Field(default_factory=_now)


class Mailbox(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(foreign_key="tenant.id")
    email: str = Field(index=True)
    display_name: str = ""
    integrated: bool = True
    created_at: datetime = Field(default_factory=_now)


class UserMailbox(SQLModel, table=True):
    """Links a signed-in user to one or more integrated mailboxes."""
    __table_args__ = (UniqueConstraint("user_email", "mailbox_id", name="uq_user_mailbox"),)

    id: int | None = Field(default=None, primary_key=True)
    user_email: str = Field(index=True)
    mailbox_id: int = Field(foreign_key="mailbox.id", index=True)
    created_at: datetime = Field(default_factory=_now)


class MailboxVerification(SQLModel, table=True):
    """Short-lived inbox ownership code emailed via the Graph service account."""
    __table_args__ = (
        UniqueConstraint("user_email", "mailbox_email", name="uq_mailbox_verification"),
    )

    id: int | None = Field(default=None, primary_key=True)
    user_email: str = Field(index=True)
    mailbox_email: str = Field(index=True)
    code: str
    expires_at: datetime
    attempts: int = 0
    created_at: datetime = Field(default_factory=_now)


class Team(SQLModel, table=True):
    """Team keyed by IdP group claim slug (e.g. team-finance)."""
    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(index=True, unique=True)
    name: str
    description: str = ""
    created_at: datetime = Field(default_factory=_now)


class TeamMember(SQLModel, table=True):
    """M:N user email <-> team (claim-synced on login)."""
    __table_args__ = (UniqueConstraint("team_id", "user_email", name="uq_team_member"),)

    id: int | None = Field(default=None, primary_key=True)
    team_id: int = Field(foreign_key="team.id", index=True)
    user_email: str = Field(index=True)
    created_at: datetime = Field(default_factory=_now)


class Flow(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    mailbox_id: int = Field(foreign_key="mailbox.id")
    owner_email: str | None = Field(default=None, index=True)
    name: str
    active: bool = False
    document: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JsonType))
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class TeamFlow(SQLModel, table=True):
    """M:N team <-> shared flow (members can contribute)."""
    __table_args__ = (UniqueConstraint("team_id", "flow_id", name="uq_team_flow"),)

    id: int | None = Field(default=None, primary_key=True)
    team_id: int = Field(foreign_key="team.id", index=True)
    flow_id: int = Field(foreign_key="flow.id", index=True)
    shared_by_email: str = ""
    created_at: datetime = Field(default_factory=_now)


class Template(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(index=True)
    name: str
    description: str = ""
    document: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JsonType))


class ReplyTemplate(SQLModel, table=True):
    """A reusable auto-reply body owned by a user (referenced by reply nodes)."""
    id: int | None = Field(default=None, primary_key=True)
    owner_email: str = Field(index=True)
    name: str
    body: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class ClassificationTemplate(SQLModel, table=True):
    """A reusable category set + rules owned by a user (referenced by classify nodes)."""
    id: int | None = Field(default=None, primary_key=True)
    owner_email: str = Field(index=True)
    name: str
    categories: str = ""
    rules: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Run(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    flow_id: int = Field(foreign_key="flow.id")
    mailbox_email: str = ""
    status: str = "ok"
    dry_run: bool = True
    result: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JsonType))
    created_at: datetime = Field(default_factory=_now)


class RagCollection(SQLModel, table=True):
    """Named RAG corpus scoped to a mailbox (pgvector-ready)."""
    __table_args__ = (UniqueConstraint("mailbox_id", "key", name="uq_rag_collection_mailbox_key"),)

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(index=True)
    name: str
    description: str = ""
    mailbox_id: int = Field(foreign_key="mailbox.id", index=True)
    owner_email: str = Field(default="", index=True)
    team_id: int | None = Field(default=None, foreign_key="team.id", index=True)
    embedding_model: str = ""
    dimensions: int = 0
    chunk_size: int = 512
    chunk_overlap: int = 64
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class RagChunk(SQLModel, table=True):
    """Chunk + embedding. embedding is JSON float[] (SQLite); Postgres may use Vector later."""
    __table_args__ = (
        UniqueConstraint("collection_id", "message_id", "chunk_index", name="uq_rag_chunk"),
    )

    id: int | None = Field(default=None, primary_key=True)
    collection_id: int = Field(foreign_key="ragcollection.id", index=True)
    message_id: str = Field(index=True)
    folder: str = ""
    chunk_index: int = 0
    content: str = ""
    metadata_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JsonType))
    embedding: list[float] = Field(default_factory=list, sa_column=Column(JsonType))
    created_at: datetime = Field(default_factory=_now)
