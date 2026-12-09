"""escrow_deals.arbiter_id: indexed arbiter lookup (audit M4).

Revision ID: b7e3c1a9d402
Revises: a1d17c0e5f01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7e3c1a9d402"
down_revision = "a1d17c0e5f01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("escrow_deals", sa.Column("arbiter_id", sa.String(64), nullable=True))
    op.create_index("ix_escrow_deals_arbiter_id", "escrow_deals", ["arbiter_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("UPDATE escrow_deals SET arbiter_id = meta->'arbiter'->>'user_id' "
                   "WHERE meta->'arbiter'->>'user_id' IS NOT NULL")
    else:
        op.execute("UPDATE escrow_deals SET arbiter_id = json_extract(meta, '$.arbiter.user_id') "
                   "WHERE json_extract(meta, '$.arbiter.user_id') IS NOT NULL")


def downgrade() -> None:
    op.drop_index("ix_escrow_deals_arbiter_id", table_name="escrow_deals")
    op.drop_column("escrow_deals", "arbiter_id")
