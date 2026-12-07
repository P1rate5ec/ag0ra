"""merge feed link and neutral ground runs

Revision ID: 515a95ae5a98
Revises: 7c1e0a9d2b44, bd9e059d7e0d
Create Date: 2026-12-06 00:01:27.629576
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = '515a95ae5a98'
down_revision = ('7c1e0a9d2b44', 'bd9e059d7e0d')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
