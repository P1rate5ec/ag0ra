"""safety controls: mutes, restricts, muted words, contact preferences; connect request folder

Revision ID: 31726e50a1c8
Revises: a9e13c0b7f21
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "31726e50a1c8"
down_revision = "a9e13c0b7f21"
branch_labels = None
depends_on = None


def _stamps() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def _pair_table(name: str, a: str, b: str, uq: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(a, sa.String(64), nullable=False),
        sa.Column(b, sa.String(64), nullable=False),
        *_stamps(),
        sa.UniqueConstraint(a, b, name=uq),
    )
    op.create_index(f"ix_{name}_{a}", name, [a])
    op.create_index(f"ix_{name}_{b}", name, [b])


def upgrade() -> None:
    _pair_table("moderation_mutes", "muter_id", "muted_id", "uq_moderation_mute")
    _pair_table("moderation_restricts", "restricter_id", "restricted_id", "uq_moderation_restrict")
    op.create_table(
        "moderation_muted_words",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("phrase", sa.String(100), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("user_id", "phrase", name="uq_moderation_muted_word"),
    )
    op.create_index("ix_moderation_muted_words_user_id", "moderation_muted_words", ["user_id"])
    op.create_table(
        "moderation_contact_prefs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("allow", sa.String(16), nullable=False, server_default="everyone"),
        sa.Column("outside", sa.String(16), nullable=False, server_default="filter"),
        *_stamps(),
    )
    op.create_index("ix_moderation_contact_prefs_user_id", "moderation_contact_prefs", ["user_id"], unique=True)
    with op.batch_alter_table("requests_requests") as b:
        b.add_column(sa.Column("folder", sa.String(16), nullable=False, server_default="inbox"))
    op.create_index("ix_requests_requests_folder", "requests_requests", ["folder"])


def downgrade() -> None:
    op.drop_index("ix_requests_requests_folder", table_name="requests_requests")
    with op.batch_alter_table("requests_requests") as b:
        b.drop_column("folder")
    op.drop_index("ix_moderation_contact_prefs_user_id", table_name="moderation_contact_prefs")
    op.drop_table("moderation_contact_prefs")
    op.drop_index("ix_moderation_muted_words_user_id", table_name="moderation_muted_words")
    op.drop_table("moderation_muted_words")
    for name, a, b in (("moderation_restricts", "restricter_id", "restricted_id"), ("moderation_mutes", "muter_id", "muted_id")):
        op.drop_index(f"ix_{name}_{b}", table_name=name)
        op.drop_index(f"ix_{name}_{a}", table_name=name)
        op.drop_table(name)
