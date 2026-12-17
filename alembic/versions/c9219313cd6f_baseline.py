"""baseline

Revision ID: c9219313cd6f
Revises:
Create Date: 2026-07-16 06:58:44.735047

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c9219313cd6f"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "classificationtemplate",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_email", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("categories", sa.String(), nullable=False),
        sa.Column("rules", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_classificationtemplate_owner_email"),
        "classificationtemplate",
        ["owner_email"],
        unique=False,
    )
    op.create_table(
        "mailboxverification",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("mailbox_email", sa.String(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_email", "mailbox_email", name="uq_mailbox_verification"),
    )
    op.create_index(
        op.f("ix_mailboxverification_mailbox_email"),
        "mailboxverification",
        ["mailbox_email"],
        unique=False,
    )
    op.create_index(
        op.f("ix_mailboxverification_user_email"),
        "mailboxverification",
        ["user_email"],
        unique=False,
    )
    op.create_table(
        "replytemplate",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_email", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_replytemplate_owner_email"),
        "replytemplate",
        ["owner_email"],
        unique=False,
    )
    op.create_table(
        "team",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_team_key"), "team", ["key"], unique=True)
    op.create_table(
        "template",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("document", _json(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_template_key"), "template", ["key"], unique=False)
    op.create_table(
        "tenant",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "mailbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("integrated", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_mailbox_email"), "mailbox", ["email"], unique=False)
    op.create_table(
        "teammember",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["team.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "user_email", name="uq_team_member"),
    )
    op.create_index(op.f("ix_teammember_team_id"), "teammember", ["team_id"], unique=False)
    op.create_index(op.f("ix_teammember_user_email"), "teammember", ["user_email"], unique=False)
    op.create_table(
        "flow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mailbox_id", sa.Integer(), nullable=False),
        sa.Column("owner_email", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("document", _json(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["mailbox_id"], ["mailbox.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_flow_owner_email"), "flow", ["owner_email"], unique=False)
    op.create_table(
        "ragcollection",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("mailbox_id", sa.Integer(), nullable=False),
        sa.Column("owner_email", sa.String(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=True),
        sa.Column("embedding_model", sa.String(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["mailbox_id"], ["mailbox.id"]),
        sa.ForeignKeyConstraint(["team_id"], ["team.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mailbox_id", "key", name="uq_rag_collection_mailbox_key"),
    )
    op.create_index(op.f("ix_ragcollection_key"), "ragcollection", ["key"], unique=False)
    op.create_index(
        op.f("ix_ragcollection_mailbox_id"), "ragcollection", ["mailbox_id"], unique=False
    )
    op.create_index(
        op.f("ix_ragcollection_owner_email"), "ragcollection", ["owner_email"], unique=False
    )
    op.create_index(op.f("ix_ragcollection_team_id"), "ragcollection", ["team_id"], unique=False)
    op.create_table(
        "usermailbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("mailbox_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["mailbox_id"], ["mailbox.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_email", "mailbox_id", name="uq_user_mailbox"),
    )
    op.create_index(op.f("ix_usermailbox_mailbox_id"), "usermailbox", ["mailbox_id"], unique=False)
    op.create_index(op.f("ix_usermailbox_user_email"), "usermailbox", ["user_email"], unique=False)
    op.create_table(
        "ragchunk",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("collection_id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=False),
        sa.Column("folder", sa.String(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column("metadata_json", _json(), nullable=True),
        sa.Column("embedding", _json(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["ragcollection.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("collection_id", "message_id", "chunk_index", name="uq_rag_chunk"),
    )
    op.create_index(op.f("ix_ragchunk_collection_id"), "ragchunk", ["collection_id"], unique=False)
    op.create_index(op.f("ix_ragchunk_message_id"), "ragchunk", ["message_id"], unique=False)
    op.create_table(
        "run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flow_id", sa.Integer(), nullable=False),
        sa.Column("mailbox_email", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("result", _json(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["flow_id"], ["flow.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "teamflow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("flow_id", sa.Integer(), nullable=False),
        sa.Column("shared_by_email", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["flow_id"], ["flow.id"]),
        sa.ForeignKeyConstraint(["team_id"], ["team.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "flow_id", name="uq_team_flow"),
    )
    op.create_index(op.f("ix_teamflow_flow_id"), "teamflow", ["flow_id"], unique=False)
    op.create_index(op.f("ix_teamflow_team_id"), "teamflow", ["team_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_teamflow_team_id"), table_name="teamflow")
    op.drop_index(op.f("ix_teamflow_flow_id"), table_name="teamflow")
    op.drop_table("teamflow")
    op.drop_table("run")
    op.drop_index(op.f("ix_ragchunk_message_id"), table_name="ragchunk")
    op.drop_index(op.f("ix_ragchunk_collection_id"), table_name="ragchunk")
    op.drop_table("ragchunk")
    op.drop_index(op.f("ix_usermailbox_user_email"), table_name="usermailbox")
    op.drop_index(op.f("ix_usermailbox_mailbox_id"), table_name="usermailbox")
    op.drop_table("usermailbox")
    op.drop_index(op.f("ix_ragcollection_team_id"), table_name="ragcollection")
    op.drop_index(op.f("ix_ragcollection_owner_email"), table_name="ragcollection")
    op.drop_index(op.f("ix_ragcollection_mailbox_id"), table_name="ragcollection")
    op.drop_index(op.f("ix_ragcollection_key"), table_name="ragcollection")
    op.drop_table("ragcollection")
    op.drop_index(op.f("ix_flow_owner_email"), table_name="flow")
    op.drop_table("flow")
    op.drop_index(op.f("ix_teammember_user_email"), table_name="teammember")
    op.drop_index(op.f("ix_teammember_team_id"), table_name="teammember")
    op.drop_table("teammember")
    op.drop_index(op.f("ix_mailbox_email"), table_name="mailbox")
    op.drop_table("mailbox")
    op.drop_table("tenant")
    op.drop_index(op.f("ix_template_key"), table_name="template")
    op.drop_table("template")
    op.drop_index(op.f("ix_team_key"), table_name="team")
    op.drop_table("team")
    op.drop_index(op.f("ix_replytemplate_owner_email"), table_name="replytemplate")
    op.drop_table("replytemplate")
    op.drop_index(op.f("ix_mailboxverification_user_email"), table_name="mailboxverification")
    op.drop_index(op.f("ix_mailboxverification_mailbox_email"), table_name="mailboxverification")
    op.drop_table("mailboxverification")
    op.drop_index(
        op.f("ix_classificationtemplate_owner_email"), table_name="classificationtemplate"
    )
    op.drop_table("classificationtemplate")
