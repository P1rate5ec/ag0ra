"""Keycloak webhook replay guard (independent review, safety #9): digests of accepted signed calls.

Revision ID: d1e2f3a4b5c6
Revises: c4d5e6f7a8b9
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d1e2f3a4b5c6"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_webhook_replays",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_account_webhook_replays_digest", "account_webhook_replays", ["digest"], unique=True)
    op.create_index("ix_account_webhook_replays_seen_at", "account_webhook_replays", ["seen_at"])


def downgrade() -> None:
    op.drop_index("ix_account_webhook_replays_seen_at", table_name="account_webhook_replays")
    op.drop_index("ix_account_webhook_replays_digest", table_name="account_webhook_replays")
    op.drop_table("account_webhook_replays")
