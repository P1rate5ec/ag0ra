"""byoagent: per-agent, per-group grants (an external agent no longer inherits its owner's group reach)

Revision ID: e5a1c9b7d342
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:00:00
"""
import sqlalchemy as sa
from alembic import op

import agora.core.db

revision = 'e5a1c9b7d342'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None

T = 'byoagent_agent_group_grants'


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column('agent_id', sa.String(length=64), nullable=False),
        sa.Column('owner_id', sa.String(length=64), nullable=False),
        sa.Column('group_id', sa.String(length=64), nullable=False),
        sa.Column('scopes', agora.core.db.JSONType(), nullable=False),
        sa.Column('granted_by', sa.String(length=64), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.String(length=64), nullable=True),
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('agent_id', 'owner_id', 'group_id'):
        op.create_index(op.f(f'ix_{T}_{col}'), T, [col], unique=False)


def downgrade() -> None:
    for col in ('agent_id', 'owner_id', 'group_id'):
        op.drop_index(op.f(f'ix_{T}_{col}'), table_name=T)
    op.drop_table(T)
