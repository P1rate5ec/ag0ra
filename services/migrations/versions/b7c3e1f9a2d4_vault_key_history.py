"""vault_key_history: key history, per-viewer verified fingerprints, key-change marks on shares (audit H8).

Revision ID: b7c3e1f9a2d4
Revises: a1d17c0e5f01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c3e1f9a2d4"
down_revision = "a1d17c0e5f01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vault_keys", sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("vault_shares", sa.Column("recipient_fingerprint", sa.String(64), nullable=True))
    op.add_column("vault_shares", sa.Column("recipient_key_retired_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "vault_key_history",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("public_key", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_vault_key_history_user_id", "vault_key_history", ["user_id"])
    op.create_table(
        "vault_key_verifications",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("viewer_id", sa.String(64), nullable=False),
        sa.Column("subject_id", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("viewer_id", "subject_id", name="uq_vault_key_verifications_pair"),
    )
    op.create_index("ix_vault_key_verifications_viewer_id", "vault_key_verifications", ["viewer_id"])
    op.create_index("ix_vault_key_verifications_subject_id", "vault_key_verifications", ["subject_id"])


def downgrade() -> None:
    op.drop_table("vault_key_verifications")
    op.drop_table("vault_key_history")
    op.drop_column("vault_shares", "recipient_key_retired_at")
    op.drop_column("vault_shares", "recipient_fingerprint")
    op.drop_column("vault_keys", "changed_at")
