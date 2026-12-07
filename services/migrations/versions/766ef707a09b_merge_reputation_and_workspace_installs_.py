"""merge reputation and workspace installs heads

Revision ID: 766ef707a09b
Revises: 37bc266d5f68, 828d7291e763
Create Date: 2026-12-06 08:49:57.575752
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = '766ef707a09b'
down_revision = ('37bc266d5f68', '828d7291e763')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
