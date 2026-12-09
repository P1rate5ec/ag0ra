"""chat read markers (Kimi V1 Phase 2 item 4: unread state for the Chats screen; ids only, never message text)

Revision ID: c4a7d2e9b1f3
Revises: e1f2a3b4c5d6
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c4a7d2e9b1f3"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_read_markers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", sa.String(length=200), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "conversation_id", name="uq_chat_read_marker"),
    )
    op.create_index(op.f("ix_chat_read_markers_user_id"), "chat_read_markers", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_chat_read_markers_user_id"), table_name="chat_read_markers")
    op.drop_table("chat_read_markers")
