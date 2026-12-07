"""support tickets and messages

Revision ID: a69814325ce6
Revises: a9e13c0b7f21
Create Date: 2026-12-07 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = 'a69814325ce6'
down_revision = 'a9e13c0b7f21'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('support_tickets',
    sa.Column('user_id', sa.String(length=64), nullable=True),
    sa.Column('contact_email', sa.String(length=254), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('sender_key', sa.String(length=64), nullable=True),
    sa.Column('category', sa.String(length=24), nullable=False),
    sa.Column('privacy_kind', sa.String(length=24), nullable=True),
    sa.Column('subject', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('due_by', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_activity_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    for col in ('user_id', 'sender_key', 'category', 'status', 'last_activity_at'):
        op.create_index(op.f(f'ix_support_tickets_{col}'), 'support_tickets', [col], unique=False)
    op.create_table('support_messages',
    sa.Column('ticket_id', sa.String(length=64), nullable=False),
    sa.Column('author_id', sa.String(length=64), nullable=True),
    sa.Column('from_staff', sa.Boolean(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_support_messages_ticket_id'), 'support_messages', ['ticket_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_support_messages_ticket_id'), table_name='support_messages')
    op.drop_table('support_messages')
    for col in ('user_id', 'sender_key', 'category', 'status', 'last_activity_at'):
        op.drop_index(op.f(f'ix_support_tickets_{col}'), table_name='support_tickets')
    op.drop_table('support_tickets')
