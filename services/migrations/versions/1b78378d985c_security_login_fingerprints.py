"""security: known sign-in fingerprints for new-sign-in alerts

Revision ID: 1b78378d985c
Revises: a9e13c0b7f21
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "1b78378d985c"
down_revision = "a9e13c0b7f21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "security_login_fingerprints",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "fingerprint", name="uq_security_fp_user"),
    )
    op.create_index("ix_security_login_fingerprints_user_id", "security_login_fingerprints", ["user_id"])
    op.create_index("ix_security_login_fingerprints_last_seen", "security_login_fingerprints", ["last_seen"])


def downgrade() -> None:
    op.drop_index("ix_security_login_fingerprints_last_seen", table_name="security_login_fingerprints")
    op.drop_index("ix_security_login_fingerprints_user_id", table_name="security_login_fingerprints")
    op.drop_table("security_login_fingerprints")
