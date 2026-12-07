"""merge security hardening lanes

Revision ID: f0a1b2c3d4e5
Revises: e2a7c4b19f05, e4f1a9c2d7b3, e5a1c9b7d342, e5a1d0c4b7f2, e5a3c7b19d42, e7a5c2d9f041, e8a4c2f71b05
Create Date: 2026-12-06 07:21:58.385367
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = 'f0a1b2c3d4e5'
down_revision = ('e2a7c4b19f05', 'e4f1a9c2d7b3', 'e5a1c9b7d342', 'e5a1d0c4b7f2', 'e5a3c7b19d42', 'e7a5c2d9f041', 'e8a4c2f71b05')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
