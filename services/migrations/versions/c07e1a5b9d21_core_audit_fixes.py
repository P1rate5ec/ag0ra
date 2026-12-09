"""core audit fixes: one active group membership per (group, user) (M1) and AI budget counters (H5).

Revision ID: c07e1a5b9d21
Revises: a1d17c0e5f01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c07e1a5b9d21"
down_revision = "a1d17c0e5f01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Close duplicate ACTIVE memberships first (keep the earliest joined row of each pair), so the index can build.
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, group_id, user_id FROM group_members WHERE left_at IS NULL ORDER BY group_id, user_id, joined_at, id"
    )).fetchall()
    seen: set[tuple[str, str]] = set()
    dupes = []
    for rid, gid, uid in rows:
        if (gid, uid) in seen:
            dupes.append(rid)
        seen.add((gid, uid))
    for rid in dupes:
        conn.execute(sa.text("UPDATE group_members SET left_at = CURRENT_TIMESTAMP WHERE id = :id"), {"id": rid})
    op.create_index("uq_group_members_active", "group_members", ["group_id", "user_id"], unique=True,
                    postgresql_where=sa.text("left_at IS NULL"), sqlite_where=sa.text("left_at IS NULL"))

    op.create_table(
        "agents_budget_counters",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("scope_type", sa.String(16), nullable=False),
        sa.Column("scope_id", sa.String(64), nullable=False),
        sa.Column("period", sa.String(16), nullable=False),
        sa.Column("tokens", sa.BigInteger(), nullable=False),
        sa.Column("usd", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("scope_type", "scope_id", "period", name="uq_agents_budget_counters_scope"),
    )
    op.create_index("ix_agents_budget_counters_created_at", "agents_budget_counters", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_agents_budget_counters_created_at", table_name="agents_budget_counters")
    op.drop_table("agents_budget_counters")
    op.drop_index("uq_group_members_active", table_name="group_members")
