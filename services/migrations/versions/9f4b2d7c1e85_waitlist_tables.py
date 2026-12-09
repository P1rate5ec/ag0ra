"""waitlist entries and anonymous counters (public waitlist, double opt-in; no IP, tokens hashed)

Revision ID: 9f4b2d7c1e85
Revises: a0b1c2d3e4f5
Create Date: 2026-12-09 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '9f4b2d7c1e85'
down_revision = 'a0b1c2d3e4f5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('waitlist_counters',
    sa.Column('name', sa.String(length=32), nullable=False),
    sa.Column('value', sa.Integer(), nullable=False),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('waitlist_entries',
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('field', sa.String(length=32), nullable=False),
    sa.Column('field_other', sa.String(length=60), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('lang', sa.String(length=5), nullable=False),
    sa.Column('consent_version', sa.String(length=40), nullable=False),
    sa.Column('consent_sender', sa.String(length=500), nullable=False),
    sa.Column('consented_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('confirm_token_hash', sa.String(length=64), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('confirmation_sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('confirm_token_hash')
    )
    op.create_index(op.f('ix_waitlist_entries_confirmation_sent_at'), 'waitlist_entries', ['confirmation_sent_at'], unique=False)
    op.create_index(op.f('ix_waitlist_entries_email'), 'waitlist_entries', ['email'], unique=True)
    op.create_index(op.f('ix_waitlist_entries_expires_at'), 'waitlist_entries', ['expires_at'], unique=False)
    op.create_index(op.f('ix_waitlist_entries_field'), 'waitlist_entries', ['field'], unique=False)
    op.create_index(op.f('ix_waitlist_entries_status'), 'waitlist_entries', ['status'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_waitlist_entries_status'), table_name='waitlist_entries')
    op.drop_index(op.f('ix_waitlist_entries_field'), table_name='waitlist_entries')
    op.drop_index(op.f('ix_waitlist_entries_expires_at'), table_name='waitlist_entries')
    op.drop_index(op.f('ix_waitlist_entries_email'), table_name='waitlist_entries')
    op.drop_index(op.f('ix_waitlist_entries_confirmation_sent_at'), table_name='waitlist_entries')
    op.drop_table('waitlist_entries')
    op.drop_table('waitlist_counters')
