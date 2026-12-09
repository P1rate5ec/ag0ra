"""Side-effect outbox: one pending row per key, enforced by a partial unique index (review finding 10).

`sideeffects.enqueue` deduped keys with SELECT-then-INSERT, so two concurrent transactions could both insert the
same pending key. Before the index is built, older duplicate pending rows of a key are marked done with
last_error "superseded" (they carry the same intent as the newest one; handlers are idempotent and the chat-sync
handlers decide from current state), so the index can always be created. Downgrade drops the index only.

Revision ID: f3b9c2d8e1a4
Revises: c4d5e6f7a8b9
"""
from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "f3b9c2d8e1a4"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None

WHERE = "status = 'pending' AND key <> ''"


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text(f"SELECT id, key FROM core_side_effects WHERE {WHERE} "
                                "ORDER BY key, created_at DESC, id DESC")).all()
    seen: set[str] = set()
    stale: list[str] = []
    for rid, key in rows:
        if key in seen:
            stale.append(rid)
        seen.add(key)
    now = datetime.now(UTC)
    for rid in stale:
        conn.execute(sa.text("UPDATE core_side_effects SET status = 'done', last_error = 'superseded', done_at = :now "
                             "WHERE id = :id"), {"now": now, "id": rid})
    op.create_index("uq_core_side_effects_pending_key", "core_side_effects", ["key"], unique=True,
                    postgresql_where=sa.text(WHERE), sqlite_where=sa.text(WHERE))


def downgrade() -> None:
    op.drop_index("uq_core_side_effects_pending_key", table_name="core_side_effects")
