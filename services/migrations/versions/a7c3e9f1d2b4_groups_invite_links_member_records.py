"""groups: signed invite links and membership records (Kimi M10, third-pass N14)

Revision ID: a7c3e9f1d2b4
Revises: e1f2a3b4c5d6
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a7c3e9f1d2b4"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "groups_invite_links",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_uses", sa.Integer(), nullable=False),
        sa.Column("uses", sa.Integer(), server_default="0", nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(length=64), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_groups_invite_links_group_id"), "groups_invite_links", ["group_id"], unique=False)
    op.create_table(
        "groups_member_records",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("via", sa.String(length=16), nullable=False),
        sa.Column("by_user_id", sa.String(length=64), nullable=True),
        sa.Column("link_id", sa.String(length=64), nullable=True),
        sa.Column("acted_by", sa.String(length=64), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "user_id", name="uq_groups_member_records"),
    )
    op.create_index(op.f("ix_groups_member_records_group_id"), "groups_member_records", ["group_id"], unique=False)
    op.create_index(op.f("ix_groups_member_records_user_id"), "groups_member_records", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_groups_member_records_user_id"), table_name="groups_member_records")
    op.drop_index(op.f("ix_groups_member_records_group_id"), table_name="groups_member_records")
    op.drop_table("groups_member_records")
    op.drop_index(op.f("ix_groups_invite_links_group_id"), table_name="groups_invite_links")
    op.drop_table("groups_invite_links")
