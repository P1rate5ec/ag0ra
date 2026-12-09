"""account: tracked erasures (audit H4) and under-13 refusal markers (audit C1).

Revision ID: b4c1e7a2d9f3
Revises: a1d17c0e5f01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b4c1e7a2d9f3"
down_revision = "a1d17c0e5f01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_age_refusals",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("subject_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_account_age_refusals_subject_hash", "account_age_refusals", ["subject_hash"], unique=True)
    op.create_index("ix_account_age_refusals_expires_at", "account_age_refusals", ["expires_at"])
    op.create_table(
        "account_erasures",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_account_erasures_user_id", "account_erasures", ["user_id"], unique=True)
    op.create_index("ix_account_erasures_status", "account_erasures", ["status"])
    op.create_table(
        "account_erasure_steps",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("erasure_id", sa.String(64), nullable=False),
        sa.Column("step", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(200), nullable=False),
        sa.Column("side_effect_id", sa.String(64), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("erasure_id", "step", name="uq_account_erasure_steps_erasure_step"),
    )
    op.create_index("ix_account_erasure_steps_erasure_id", "account_erasure_steps", ["erasure_id"])
    op.create_index("ix_account_erasure_steps_status", "account_erasure_steps", ["status"])


def downgrade() -> None:
    op.drop_table("account_erasure_steps")
    op.drop_table("account_erasures")
    op.drop_table("account_age_refusals")
