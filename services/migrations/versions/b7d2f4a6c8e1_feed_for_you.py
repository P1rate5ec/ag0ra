"""feed: For you preferences and private feedback signals

Revision ID: b7d2f4a6c8e1
Revises: b7c3d9e1f4a2
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7d2f4a6c8e1"
down_revision = "b7c3d9e1f4a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feed_preferences",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("home_default", sa.String(length=16), server_default="following", nullable=False),
        sa.Column("personalize", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("learn_from_activity", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("recommendable", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_feed_preferences_user_id"), "feed_preferences", ["user_id"], unique=True)
    op.create_table(
        "feed_signals",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("status_id", sa.String(length=64), nullable=False),
        sa.Column("author_user_id", sa.String(length=64), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "status_id", "kind", name="uq_feed_signals_user_status_kind"),
    )
    op.create_index(op.f("ix_feed_signals_user_id"), "feed_signals", ["user_id"], unique=False)
    op.create_index(op.f("ix_feed_signals_status_id"), "feed_signals", ["status_id"], unique=False)
    op.create_index(op.f("ix_feed_signals_author_user_id"), "feed_signals", ["author_user_id"], unique=False)
    op.create_index(op.f("ix_feed_signals_created_at"), "feed_signals", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("feed_signals")
    op.drop_table("feed_preferences")
