"""referee: envelope encryption with keys in a KeyService (key_ref, key_destroyed_at, wrapped_dek)

Revision ID: e7a5c2d9f041
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = 'e7a5c2d9f041'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('referee_sessions', sa.Column('key_ref', sa.String(length=96), nullable=True))
    op.add_column('referee_sessions', sa.Column('key_destroyed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('referee_secrets', sa.Column('wrapped_dek', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('referee_secrets', 'wrapped_dek')
    op.drop_column('referee_sessions', 'key_destroyed_at')
    op.drop_column('referee_sessions', 'key_ref')
