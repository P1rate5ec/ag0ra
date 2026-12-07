"""tripwire: kill switches, honeytokens (hashes only), hits, decoy groups

Revision ID: e8a4c2f71b05
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:00:00
"""
from alembic import op
import sqlalchemy as sa

import agora.core.db


revision = 'e8a4c2f71b05'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None


def _base() -> list:
    return [sa.Column('id', sa.String(length=64), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id')]


def upgrade() -> None:
    op.create_table('tripwire_switches',
                    sa.Column('name', sa.String(length=32), nullable=False),
                    sa.Column('on', sa.Boolean(), nullable=False),
                    sa.Column('reason', sa.String(length=500), nullable=False),
                    sa.Column('set_by', sa.String(length=64), nullable=False),
                    sa.Column('set_at', sa.DateTime(timezone=True), nullable=True), *_base())
    op.create_index(op.f('ix_tripwire_switches_name'), 'tripwire_switches', ['name'], unique=True)
    op.create_table('tripwire_honeytokens',
                    sa.Column('kind', sa.String(length=32), nullable=False),
                    sa.Column('token_hash', sa.String(length=64), nullable=False),
                    sa.Column('prefix', sa.String(length=16), nullable=False),
                    sa.Column('placement', sa.String(length=200), nullable=False),
                    sa.Column('created_by', sa.String(length=64), nullable=False),
                    sa.Column('active', sa.Boolean(), nullable=False), *_base())
    op.create_index(op.f('ix_tripwire_honeytokens_token_hash'), 'tripwire_honeytokens', ['token_hash'], unique=True)
    op.create_index(op.f('ix_tripwire_honeytokens_prefix'), 'tripwire_honeytokens', ['prefix'], unique=False)
    op.create_table('tripwire_hits',
                    sa.Column('source', sa.String(length=16), nullable=False),
                    sa.Column('honeytoken_id', sa.String(length=64), nullable=True),
                    sa.Column('decoy_group_id', sa.String(length=64), nullable=True),
                    sa.Column('placement', sa.String(length=200), nullable=False),
                    sa.Column('ip_prefix', sa.String(length=64), nullable=False),
                    sa.Column('ip_hash', sa.String(length=32), nullable=False),
                    sa.Column('path', sa.String(length=300), nullable=False),
                    sa.Column('user_agent', sa.String(length=300), nullable=False),
                    sa.Column('actor_user_id', sa.String(length=64), nullable=True),
                    sa.Column('response', agora.core.db.JSONType(), nullable=False), *_base())
    op.create_index(op.f('ix_tripwire_hits_honeytoken_id'), 'tripwire_hits', ['honeytoken_id'], unique=False)
    op.create_index(op.f('ix_tripwire_hits_decoy_group_id'), 'tripwire_hits', ['decoy_group_id'], unique=False)
    op.create_table('tripwire_decoy_groups',
                    sa.Column('group_id', sa.String(length=64), nullable=False),
                    sa.Column('label', sa.String(length=200), nullable=False),
                    sa.Column('created_by', sa.String(length=64), nullable=False), *_base())
    op.create_index(op.f('ix_tripwire_decoy_groups_group_id'), 'tripwire_decoy_groups', ['group_id'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_tripwire_decoy_groups_group_id'), table_name='tripwire_decoy_groups')
    op.drop_table('tripwire_decoy_groups')
    op.drop_index(op.f('ix_tripwire_hits_decoy_group_id'), table_name='tripwire_hits')
    op.drop_index(op.f('ix_tripwire_hits_honeytoken_id'), table_name='tripwire_hits')
    op.drop_table('tripwire_hits')
    op.drop_index(op.f('ix_tripwire_honeytokens_prefix'), table_name='tripwire_honeytokens')
    op.drop_index(op.f('ix_tripwire_honeytokens_token_hash'), table_name='tripwire_honeytokens')
    op.drop_table('tripwire_honeytokens')
    op.drop_index(op.f('ix_tripwire_switches_name'), table_name='tripwire_switches')
    op.drop_table('tripwire_switches')
