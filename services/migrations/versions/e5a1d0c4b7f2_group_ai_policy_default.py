"""New groups default to ai_policy humans_only (server default only; existing rows are NOT changed).

Revision ID: e5a1d0c4b7f2
Revises: 5798ffc6024f
"""
import sqlalchemy as sa
from alembic import op

revision = "e5a1d0c4b7f2"
down_revision = "5798ffc6024f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("groups") as batch:
        batch.alter_column("ai_policy", existing_type=sa.String(16), server_default="humans_only")


def downgrade() -> None:
    with op.batch_alter_table("groups") as batch:
        batch.alter_column("ai_policy", existing_type=sa.String(16), server_default=None)
