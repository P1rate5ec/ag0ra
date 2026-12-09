"""bots_dms: member-bot direct messages opened through Agora

Revision ID: b0d5e1a7c3f2
Revises: d9e8f7a6b5c4
"""
import sqlalchemy as sa
from alembic import op

revision = "b0d5e1a7c3f2"
down_revision = "d9e8f7a6b5c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bots_dms",
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", sa.String(length=200), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("bot_id", "user_id", name="uq_bots_dm"),
    )
    op.create_index("ix_bots_dms_bot_id", "bots_dms", ["bot_id"])
    op.create_index("ix_bots_dms_user_id", "bots_dms", ["user_id"])
    op.create_index("ix_bots_dms_conversation_id", "bots_dms", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_bots_dms_conversation_id", table_name="bots_dms")
    op.drop_index("ix_bots_dms_user_id", table_name="bots_dms")
    op.drop_index("ix_bots_dms_bot_id", table_name="bots_dms")
    op.drop_table("bots_dms")
