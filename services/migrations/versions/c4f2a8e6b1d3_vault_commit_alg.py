"""vault_commit_alg: record how each vault entry's content commitment was made (Kimi H3)

Existing rows were all made with the unkeyed SHA-256 commitment, so they get commit_alg = "sha256" and are
reported as legacy. New web clients send the salted, keyed "hmac-sha256-salted/v2" commitment.

Revision ID: c4f2a8e6b1d3
Revises: b0d5e1a7c3f2
"""
import sqlalchemy as sa
from alembic import op

revision = "c4f2a8e6b1d3"
down_revision = "b0d5e1a7c3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("vault_entries") as batch:
        batch.add_column(sa.Column("commit_alg", sa.String(length=40), nullable=False, server_default="sha256"))


def downgrade() -> None:
    with op.batch_alter_table("vault_entries") as batch:
        batch.drop_column("commit_alg")
