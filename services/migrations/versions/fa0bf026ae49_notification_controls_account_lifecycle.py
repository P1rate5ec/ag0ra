"""notification controls (pause, e-mail) and account privacy/lifecycle (deactivate, deletion grace)

Revision ID: fa0bf026ae49
Revises: a9e13c0b7f21
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "fa0bf026ae49"
down_revision = "a9e13c0b7f21"
branch_labels = None
depends_on = None


def _base_cols() -> list[sa.Column]:
    return [sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    with op.batch_alter_table("notifications_preferences") as b:
        b.add_column(sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("email_include_body", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("email_opt_out", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("digest_last_sent_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "notifications_email_outbox",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(length=300), nullable=False),
        *_base_cols(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_email_outbox_user_id", "notifications_email_outbox", ["user_id"])
    op.create_index("ix_notifications_email_outbox_status", "notifications_email_outbox", ["status"])
    op.create_index("ix_notifications_email_outbox_next_attempt_at", "notifications_email_outbox", ["next_attempt_at"])

    op.create_table(
        "account_privacy",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("discoverable_by_email", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("search_engine_indexing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("show_online_status", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("read_receipts", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_base_cols(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_account_privacy_user_id", "account_privacy", ["user_id"], unique=True)

    op.create_table(
        "account_lifecycle",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("prior_status", sa.String(length=16), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deletion_scheduled_at", sa.DateTime(timezone=True), nullable=True),
        *_base_cols(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_account_lifecycle_user_id", "account_lifecycle", ["user_id"], unique=True)
    op.create_index("ix_account_lifecycle_deletion_scheduled_at", "account_lifecycle", ["deletion_scheduled_at"])


def downgrade() -> None:
    op.drop_table("account_lifecycle")
    op.drop_table("account_privacy")
    op.drop_table("notifications_email_outbox")
    with op.batch_alter_table("notifications_preferences") as b:
        for col in ("digest_last_sent_at", "email_opt_out", "email_include_body", "paused_until"):
            b.drop_column(col)
