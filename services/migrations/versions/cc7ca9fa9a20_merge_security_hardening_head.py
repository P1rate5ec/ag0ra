"""merge security hardening head

Revision ID: cc7ca9fa9a20
Revises: 766ef707a09b, a7c3e9f15b20
Create Date: 2026-12-06 09:22:00.240965
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = 'cc7ca9fa9a20'
down_revision = ('766ef707a09b', 'a7c3e9f15b20')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
