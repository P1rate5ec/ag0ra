"""core_side_effects: the side-effect outbox (network calls after commit).

Revision ID: a1d17c0e5f01
Revises: 7e2c9a4b1d60
"""
from __future__ import annotations

import sqlalchemy as sa
import agora.core.db
from alembic import op

revision = "a1d17c0e5f01"
down_revision = "7e2c9a4b1d60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "core_side_effects",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(100), nullable=False),
        sa.Column("key", sa.String(200), nullable=False, server_default=""),
        sa.Column("payload", agora.core.db.JSONType(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(200), nullable=False, server_default=""),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("kind", "key", "status", "next_attempt_at", "created_at"):
        op.create_index(f"ix_core_side_effects_{col}", "core_side_effects", [col])


def downgrade() -> None:
    op.drop_table("core_side_effects")
