"""agents approval binding (target, params hash, policy version, expiry, single-use consumption)

Revision ID: e5a3c7b19d42
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:00:00
"""
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from alembic import op

revision = 'e5a3c7b19d42'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('agents_approvals', sa.Column('target_id', sa.String(length=64), nullable=True))
    op.add_column('agents_approvals', sa.Column('params_hash', sa.String(length=64), nullable=True))
    op.add_column('agents_approvals', sa.Column('policy_version', sa.String(length=32), nullable=True))
    op.add_column('agents_approvals', sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('agents_approvals', sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True))
    t = sa.table('agents_approvals', sa.column('status', sa.String), sa.column('policy_version', sa.String),
                 sa.column('expires_at', sa.DateTime(timezone=True)), sa.column('consumed_at', sa.DateTime(timezone=True)))
    now = datetime.now(UTC)
    # Old approvals carry no binding: "legacy" never matches the current policy version, so none can execute;
    # pending ones may still be approved and get bound then. Already-approved rows were executed when approved.
    op.execute(t.update().values(policy_version='legacy', expires_at=now + timedelta(days=7)))
    op.execute(t.update().where(t.c.status == 'approved').values(consumed_at=now))
    with op.batch_alter_table('agents_approvals') as b:
        b.alter_column('policy_version', existing_type=sa.String(length=32), nullable=False)
        b.alter_column('expires_at', existing_type=sa.DateTime(timezone=True), nullable=False)
    op.create_index('ix_agents_approvals_expires_at', 'agents_approvals', ['expires_at'])


def downgrade() -> None:
    op.drop_index('ix_agents_approvals_expires_at', table_name='agents_approvals')
    with op.batch_alter_table('agents_approvals') as b:
        for col in ('consumed_at', 'expires_at', 'policy_version', 'params_hash', 'target_id'):
            b.drop_column(col)
