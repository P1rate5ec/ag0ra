"""neutralground runs table (container provider run step)

Revision ID: 7c1e0a9d2b44
Revises: 268da19ffde3
Create Date: 2026-12-05 23:50:00
"""
from alembic import op
import sqlalchemy as sa
import agora.core.db


revision = '7c1e0a9d2b44'
down_revision = '268da19ffde3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('neutralground_runs',
    sa.Column('session_id', sa.String(length=64), nullable=False),
    sa.Column('requested_by', sa.String(length=64), nullable=False),
    sa.Column('command', agora.core.db.JSONType(), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('exit_code', sa.Integer(), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('info', agora.core.db.JSONType(), nullable=False),
    sa.Column('outputs', agora.core.db.JSONType(), nullable=False),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_neutralground_runs_session_id'), 'neutralground_runs', ['session_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_neutralground_runs_session_id'), table_name='neutralground_runs')
    op.drop_table('neutralground_runs')
