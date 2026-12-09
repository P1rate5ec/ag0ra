"""requests: unique pending pair (audit M2) and interview participant rows (audit M4).

Adds `requests_requests.pair_key` (sorted "a:b") with a unique partial index over pending requests, after
backfilling it and withdrawing any duplicate pending requests already there (the oldest one stays pending).
Adds `requests_interview_participants`, backfilled from `requests_interviews.participant_ids`.

Revision ID: b7c3e1d2a9f4
Revises: a1d17c0e5f01
"""
from __future__ import annotations

import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "b7c3e1d2a9f4"
down_revision = "a1d17c0e5f01"
branch_labels = None
depends_on = None

PENDING = sa.text("status = 'pending'")


def upgrade() -> None:
    bind = op.get_bind()
    pg = bind.dialect.name == "postgresql"
    with op.batch_alter_table("requests_requests") as b:
        b.add_column(sa.Column("pair_key", sa.String(130), nullable=False, server_default=""))
    lo, hi = ("LEAST", "GREATEST") if pg else ("MIN", "MAX")
    op.execute(f"UPDATE requests_requests SET pair_key = {lo}(from_user_id, to_user_id) || ':' || "
               f"{hi}(from_user_id, to_user_id)")
    op.execute("UPDATE requests_requests SET status = 'withdrawn' WHERE status = 'pending' AND EXISTS ("
               "SELECT 1 FROM requests_requests o WHERE o.status = 'pending' AND o.pair_key = requests_requests.pair_key "
               "AND (o.created_at < requests_requests.created_at OR "
               "(o.created_at = requests_requests.created_at AND o.id < requests_requests.id)))")
    op.create_index("uq_requests_pending_pair", "requests_requests", ["pair_key"], unique=True,
                    postgresql_where=PENDING, sqlite_where=PENDING)

    op.create_table(
        "requests_interview_participants",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("interview_id", sa.String(64), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.UniqueConstraint("interview_id", "user_id", name="uq_requests_interview_participant"),
    )
    op.create_index("ix_requests_interview_participants_interview_id", "requests_interview_participants", ["interview_id"])
    op.create_index("ix_requests_interview_participants_user_id", "requests_interview_participants", ["user_id"])
    table = sa.table("requests_interview_participants", sa.column("id", sa.String), sa.column("interview_id", sa.String),
                     sa.column("user_id", sa.String))
    rows = []
    for iv_id, ids in bind.execute(sa.text("SELECT id, participant_ids FROM requests_interviews")).all():
        if isinstance(ids, str):
            ids = json.loads(ids or "[]")
        for uid in dict.fromkeys(str(u) for u in (ids or []) if u):
            rows.append({"id": uuid.uuid4().hex, "interview_id": iv_id, "user_id": uid})
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    op.drop_table("requests_interview_participants")
    op.drop_index("uq_requests_pending_pair", table_name="requests_requests")
    with op.batch_alter_table("requests_requests") as b:
        b.drop_column("pair_key")
