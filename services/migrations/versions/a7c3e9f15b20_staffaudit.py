"""staffaudit: staff access log, subject index, break-glass grants

Revision ID: a7c3e9f15b20
Revises: f1b2c3d4e5f6
Create Date: 2026-12-06 08:30:00
"""
from alembic import op
import sqlalchemy as sa

import agora.core.db


revision = 'a7c3e9f15b20'
down_revision = 'f1b2c3d4e5f6'
branch_labels = None
depends_on = None


def _ts() -> list:
    return [sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table('staffaudit_access',
                    sa.Column('id', sa.String(length=64), nullable=False),
                    sa.Column('staff_user_id', sa.String(length=64), nullable=False),
                    sa.Column('role', sa.String(length=16), nullable=False),
                    sa.Column('action', sa.String(length=80), nullable=False),
                    sa.Column('subject_user_ids', agora.core.db.JSONType(), nullable=False),
                    sa.Column('resource_type', sa.String(length=64), nullable=False),
                    sa.Column('resource_id', sa.String(length=128), nullable=False),
                    sa.Column('reason', sa.String(length=1000), nullable=False),
                    sa.Column('break_glass_id', sa.String(length=64), nullable=True),
                    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
                    *_ts(), sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_staffaudit_access_staff_user_id'), 'staffaudit_access', ['staff_user_id'])
    op.create_index(op.f('ix_staffaudit_access_action'), 'staffaudit_access', ['action'])
    op.create_index(op.f('ix_staffaudit_access_at'), 'staffaudit_access', ['at'])
    op.create_table('staffaudit_subjects',
                    sa.Column('id', sa.String(length=64), nullable=False),
                    sa.Column('access_id', sa.String(length=64), nullable=False),
                    sa.Column('subject_user_id', sa.String(length=64), nullable=False),
                    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_staffaudit_subjects_access_id'), 'staffaudit_subjects', ['access_id'])
    op.create_index(op.f('ix_staffaudit_subjects_subject_user_id'), 'staffaudit_subjects', ['subject_user_id'])
    op.create_index(op.f('ix_staffaudit_subjects_at'), 'staffaudit_subjects', ['at'])
    op.create_table('staffaudit_breakglass',
                    sa.Column('id', sa.String(length=64), nullable=False),
                    sa.Column('requester_id', sa.String(length=64), nullable=False),
                    sa.Column('requester_role', sa.String(length=16), nullable=False),
                    sa.Column('action', sa.String(length=80), nullable=False),
                    sa.Column('subject_user_ids', agora.core.db.JSONType(), nullable=False),
                    sa.Column('resource_type', sa.String(length=64), nullable=False),
                    sa.Column('resource_id', sa.String(length=128), nullable=False),
                    sa.Column('reason', sa.String(length=1000), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('approver_id', sa.String(length=64), nullable=True),
                    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('used', sa.Boolean(), nullable=False),
                    *_ts(), sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_staffaudit_breakglass_requester_id'), 'staffaudit_breakglass', ['requester_id'])
    op.create_index(op.f('ix_staffaudit_breakglass_status'), 'staffaudit_breakglass', ['status'])


def downgrade() -> None:
    op.drop_table('staffaudit_breakglass')
    op.drop_table('staffaudit_subjects')
    op.drop_table('staffaudit_access')
