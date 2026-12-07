"""event outbox table; minimize payloads already stored in event_log

Revision ID: e4f1a9c2d7b3
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:00:00
"""
import json

import sqlalchemy as sa
from alembic import op

import agora.core.db

revision = 'e4f1a9c2d7b3'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('event_outbox',
                    sa.Column('event_id', sa.String(length=64), nullable=False),
                    sa.Column('type', sa.String(length=100), nullable=False),
                    sa.Column('payload', agora.core.db.JSONType(), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('attempts', sa.Integer(), nullable=False),
                    sa.Column('last_error', sa.String(length=200), nullable=False),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('id', sa.String(length=64), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_event_outbox_event_id'), 'event_outbox', ['event_id'], unique=False)
    op.create_index(op.f('ix_event_outbox_status'), 'event_outbox', ['status'], unique=False)
    op.create_index(op.f('ix_event_outbox_created_at'), 'event_outbox', ['created_at'], unique=False)
    _minimize_existing()


def _minimize_existing() -> None:
    """OPSEC P0-1: rows written before this revision hold full payloads (chat text, DMs, notifications)."""
    from agora.core.events import minimize

    conn = op.get_bind()
    log = sa.table('event_log', sa.column('id', sa.String), sa.column('type', sa.String), sa.column('payload', agora.core.db.JSONType()))
    rows = conn.execute(sa.select(log.c.id, log.c.type, log.c.payload)).fetchall()
    for rid, etype, payload in rows:
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        slim = minimize(etype, payload if isinstance(payload, dict) else {})
        if slim != payload:
            conn.execute(sa.update(log).where(log.c.id == rid).values(payload=slim))


def downgrade() -> None:
    op.drop_index(op.f('ix_event_outbox_created_at'), table_name='event_outbox')
    op.drop_index(op.f('ix_event_outbox_status'), table_name='event_outbox')
    op.drop_index(op.f('ix_event_outbox_event_id'), table_name='event_outbox')
    op.drop_table('event_outbox')
