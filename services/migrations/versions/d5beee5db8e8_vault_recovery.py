"""vault key recovery: recovery-key backups, trusted contacts (Shamir shares) and recovery requests

The server stores only client-encrypted data (backup ciphertext, shares wrapped to contacts' vault keys).

Revision ID: d5beee5db8e8
Revises: a9e13c0b7f21
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from agora.core.db import JSONType

revision = "d5beee5db8e8"
down_revision = "a9e13c0b7f21"
branch_labels = None
depends_on = None


def _base() -> list[sa.Column]:
    return [sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table("vault_backups", *_base(),
                    sa.Column("user_id", sa.String(64), nullable=False),
                    sa.Column("version", sa.Integer(), nullable=False),
                    sa.Column("ciphertext", sa.Text(), nullable=False),
                    sa.Column("nonce", sa.String(32), nullable=False),
                    sa.Column("key_check", sa.String(64), nullable=False))
    op.create_index("ix_vault_backups_user_id", "vault_backups", ["user_id"], unique=True)
    op.create_table("vault_recovery_sets", *_base(),
                    sa.Column("owner_id", sa.String(64), nullable=False),
                    sa.Column("threshold", sa.Integer(), nullable=False),
                    sa.Column("key_check", sa.String(64), nullable=False))
    op.create_index("ix_vault_recovery_sets_owner_id", "vault_recovery_sets", ["owner_id"], unique=True)
    op.create_table("vault_recovery_shares", *_base(),
                    sa.Column("set_id", sa.String(64), nullable=False),
                    sa.Column("owner_id", sa.String(64), nullable=False),
                    sa.Column("contact_id", sa.String(64), nullable=False),
                    sa.Column("envelope", JSONType(), nullable=False))
    for col in ("set_id", "owner_id", "contact_id"):
        op.create_index(f"ix_vault_recovery_shares_{col}", "vault_recovery_shares", [col])
    op.create_table("vault_recovery_requests", *_base(),
                    sa.Column("owner_id", sa.String(64), nullable=False),
                    sa.Column("set_id", sa.String(64), nullable=False),
                    sa.Column("threshold", sa.Integer(), nullable=False),
                    sa.Column("temp_public_key", sa.String(64), nullable=False),
                    sa.Column("status", sa.String(16), nullable=False),
                    sa.Column("release_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    for col in ("owner_id", "set_id"):
        op.create_index(f"ix_vault_recovery_requests_{col}", "vault_recovery_requests", [col])
    op.create_table("vault_recovery_responses", *_base(),
                    sa.Column("request_id", sa.String(64), nullable=False),
                    sa.Column("contact_id", sa.String(64), nullable=False),
                    sa.Column("decision", sa.String(16), nullable=False),
                    sa.Column("envelope", JSONType(), nullable=True))
    for col in ("request_id", "contact_id"):
        op.create_index(f"ix_vault_recovery_responses_{col}", "vault_recovery_responses", [col])


def downgrade() -> None:
    for t in ("vault_recovery_responses", "vault_recovery_requests", "vault_recovery_shares", "vault_recovery_sets",
              "vault_backups"):
        op.drop_table(t)
