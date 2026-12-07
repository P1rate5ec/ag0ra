"""ftlabs jobs: result column (training metrics, artifact URIs, weights hash)

Revision ID: b7d2e5f10c33
Revises: a41f7c3e9b10
Create Date: 2026-12-06 01:00:00
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = 'b7d2e5f10c33'
down_revision = 'a41f7c3e9b10'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('ftlabs_jobs', sa.Column('result', agora.core.db.JSONType(), nullable=False, server_default='{}'))


def downgrade() -> None:
    op.drop_column('ftlabs_jobs', 'result')
