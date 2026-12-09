"""privacy2 (third-pass N4, N9): public-only matching vector, index version, group AI windows.

Revision ID: c7d8e9f0a1b2
Revises: e1f2a3b4c5d6
Create Date: 2026-12-07
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

import agora.core.db

revision = "c7d8e9f0a1b2"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("matching_fingerprints") as b:
        b.add_column(sa.Column("public_vector", agora.core.db.EmbeddingType(), nullable=True))
        b.add_column(sa.Column("index_version", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "agents_group_ai_windows",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("policy", sa.String(length=16), nullable=False),
        sa.Column("ai_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_agents_group_ai_windows_group_id"), "agents_group_ai_windows", ["group_id"], unique=True)
    # Forward only: groups that allow AI today get AI context from this deploy on; earlier messages stay out.
    conn = op.get_bind()
    now = datetime.now(UTC)
    groups = sa.table("groups", sa.column("id", sa.String), sa.column("ai_policy", sa.String))
    win = sa.table("agents_group_ai_windows", sa.column("id", sa.String), sa.column("group_id", sa.String),
                   sa.column("policy", sa.String), sa.column("ai_since", sa.DateTime(timezone=True)),
                   sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)))
    rows = conn.execute(sa.select(groups.c.id, groups.c.ai_policy).where(groups.c.ai_policy != "humans_only")).all()
    if rows:
        op.bulk_insert(win, [{"id": uuid4().hex, "group_id": gid, "policy": pol, "ai_since": now, "created_at": now,
                              "updated_at": now} for gid, pol in rows])


def downgrade() -> None:
    op.drop_index(op.f("ix_agents_group_ai_windows_group_id"), table_name="agents_group_ai_windows")
    op.drop_table("agents_group_ai_windows")
    with op.batch_alter_table("matching_fingerprints") as b:
        b.drop_column("index_version")
        b.drop_column("public_vector")
