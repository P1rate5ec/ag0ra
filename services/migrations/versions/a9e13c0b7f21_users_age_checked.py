"""users.age_checked: sign-up age check (13+) separate from adult_confirmed (18+)

Agora is open to researchers of any age from 13 (decided by the founder 2026-12-06). Existing confirmed adults count as
age-checked.

Revision ID: a9e13c0b7f21
Revises: cc7ca9fa9a20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a9e13c0b7f21"
down_revision = "cc7ca9fa9a20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("age_checked", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE users SET age_checked = adult_confirmed")


def downgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.drop_column("age_checked")
