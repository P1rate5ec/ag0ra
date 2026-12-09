"""Identity lane, third-pass audit: clear unproven age flags (N5) and add the sign-in event feed table (N16).

N5: migration a9e13c0b7f21 copied the old bare "I am an adult" claim (POST /confirm-adult before audit C1) into
age_checked, and the check is write-once, so those accounts stayed adult for good. No column says where a flag came
from. The only proof that a flag came from the birth-date check is a `user.age_checked` event in event_log
(published only by agegate.confirm_age). The bare claim only ever set `adult_confirmed`, so only human accounts
with `adult_confirmed` and no such event are cleared (they do the one-time check again at next sign-in: the web and
phone apps send members with age_checked=false to the age step). Agents are untouched.

Review finding 6 (2026-12-07, edited in place): event_log kept events only 7 days at the time, so on a database older
than a week this used to clear EVERY account (and let a teen re-answer as an adult). Now:
- an account with age_checked and NOT adult_confirmed is never cleared (the bare claim cannot have produced it, so it
  came from a real check: a teen stays a teen);
- `user.age_checked` events are kept forever from now on (agora.core.events, retain_days=None);
- guard: if more than AGORA_AGE_RESET_MAX (default 20) accounts would be cleared, the migration REFUSES to run
  unless AGORA_AGE_RESET is set: `apply` clears them anyway, `skip` clears none (schema changes still apply).
  See docs/RELEASE.md. Editing this already-applied revision is safe: it changes no schema (databases that ran the
  old version have the same tables), the data step only became narrower, and alembic never re-runs an applied
  revision, so nothing desyncs; a follow-up migration could not undo the old run's clears anyway (the proof is gone).
Downgrade cannot restore cleared flags (they were unprovable); it only drops the new table.

Revision ID: c4e8a1f2b9d3
Revises: e1f2a3b4c5d6
"""
from __future__ import annotations

import json
import os

import sqlalchemy as sa
from alembic import op

from agora.core.db import JSONType

revision = "c4e8a1f2b9d3"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def _proven_user_ids(conn: sa.Connection) -> set[str]:
    out: set[str] = set()
    for (payload,) in conn.execute(sa.text("SELECT payload FROM event_log WHERE type = 'user.age_checked'")):
        data = json.loads(payload) if isinstance(payload, str | bytes) else payload
        if isinstance(data, dict) and data.get("user_id"):
            out.add(str(data["user_id"]))
    return out


DEFAULT_MAX_RESETS = 20


def _reset_ids(conn: sa.Connection) -> list[str]:
    """Human accounts whose adult flag cannot be proven to come from the birth-date check."""
    proven = _proven_user_ids(conn)
    rows = conn.execute(sa.text("SELECT id FROM users WHERE is_agent = :f AND adult_confirmed = :t"),
                        {"t": True, "f": False}).scalars().all()
    return [uid for uid in rows if uid not in proven]


def upgrade() -> None:
    conn = op.get_bind()
    reset = _reset_ids(conn)
    mode = os.environ.get("AGORA_AGE_RESET", "").strip().lower()
    try:
        limit = int(os.environ.get("AGORA_AGE_RESET_MAX", "") or DEFAULT_MAX_RESETS)
    except ValueError:
        limit = DEFAULT_MAX_RESETS
    if mode == "skip":
        reset = []
    elif len(reset) > limit and mode != "apply":
        raise RuntimeError(
            f"c4e8a1f2b9d3 would clear the age flags of {len(reset)} accounts (more than {limit}): their proof may "
            "have expired from event_log. Set AGORA_AGE_RESET=skip (clear none) or AGORA_AGE_RESET=apply (clear "
            "them; they redo the age check) and run the migration again. See docs/RELEASE.md.")
    for uid in reset:
        conn.execute(sa.text("UPDATE users SET age_checked = :f, adult_confirmed = :f WHERE id = :id"),
                     {"f": False, "id": uid})
    op.create_table(
        "security_event_feeds",
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("cursor_ms", sa.BigInteger(), nullable=False),
        sa.Column("seen_ids", JSONType(), nullable=False),
        sa.Column("last_ok_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=120), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source"),
    )


def downgrade() -> None:
    op.drop_table("security_event_feeds")
