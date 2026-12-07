"""bridge inbound: seen chat message ids and poller cursors

Revision ID: c3e8a1f4d920
Revises: b7d2e5f10c33
Create Date: 2026-12-06 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = 'c3e8a1f4d920'
down_revision = 'b7d2e5f10c33'
branch_labels = None
depends_on = None


def _base() -> list:
    return [sa.Column('id', sa.String(length=64), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id')]


def upgrade() -> None:
    op.create_table('bridge_chat_seen', sa.Column('message_id', sa.String(length=64), nullable=False), *_base())
    op.create_index(op.f('ix_bridge_chat_seen_message_id'), 'bridge_chat_seen', ['message_id'], unique=True)
    op.create_table('bridge_cursors', sa.Column('name', sa.String(length=128), nullable=False),
                    sa.Column('value', sa.String(length=64), nullable=False), *_base())
    op.create_index(op.f('ix_bridge_cursors_name'), 'bridge_cursors', ['name'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_bridge_cursors_name'), table_name='bridge_cursors')
    op.drop_table('bridge_cursors')
    op.drop_index(op.f('ix_bridge_chat_seen_message_id'), table_name='bridge_chat_seen')
    op.drop_table('bridge_chat_seen')
