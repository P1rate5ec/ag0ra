"""byoagent OAuth: grant versions/revocation, tokens bound to a grant version, code -> family link

The "Connect your AI" tables were never in the migration chain (they came from create_all). This revision creates
them when missing (already with the new columns) and otherwise adds the new columns, so it works on both kinds of
database. byoagent_tokens gains oauth_grant_id / oauth_grant_version.

Revision ID: e2a7c4b19f05
Revises: 5798ffc6024f
Create Date: 2026-12-06 07:30:00
"""
import sqlalchemy as sa
from alembic import op

import agora.core.db

revision = 'e2a7c4b19f05'
down_revision = '5798ffc6024f'
branch_labels = None
depends_on = None


def _ts() -> list:
    return [sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False)]


def _id() -> list:
    return [sa.Column('id', sa.String(length=64), nullable=False), sa.PrimaryKeyConstraint('id')]


def _idx(table: str, cols: list[str], unique: bool = False) -> None:
    for c in cols:
        op.create_index(op.f(f'ix_{table}_{c}'), table, [c], unique=unique)


def _create_missing(existing: set[str]) -> None:
    if 'byoagent_oauth_clients' not in existing:
        op.create_table('byoagent_oauth_clients',
                        sa.Column('client_id', sa.String(length=500), nullable=False),
                        sa.Column('kind', sa.String(length=8), nullable=False),
                        sa.Column('client_name', sa.String(length=200), nullable=False),
                        sa.Column('client_uri', sa.String(length=500), nullable=False),
                        sa.Column('redirect_uris', agora.core.db.JSONType(), nullable=False),
                        sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=True), *_ts(), *_id())
        _idx('byoagent_oauth_clients', ['client_id'], unique=True)
    if 'byoagent_oauth_requests' not in existing:
        op.create_table('byoagent_oauth_requests',
                        sa.Column('client_id', sa.String(length=500), nullable=False),
                        sa.Column('redirect_uri', sa.String(length=1000), nullable=False),
                        sa.Column('scopes', agora.core.db.JSONType(), nullable=False),
                        sa.Column('granted', agora.core.db.JSONType(), nullable=False),
                        sa.Column('state', sa.String(length=500), nullable=False),
                        sa.Column('code_challenge', sa.String(length=128), nullable=False),
                        sa.Column('resource', sa.String(length=500), nullable=False),
                        sa.Column('status', sa.String(length=12), nullable=False),
                        sa.Column('owner_id', sa.String(length=64), nullable=True),
                        sa.Column('agent_id', sa.String(length=64), nullable=True),
                        sa.Column('code_hash', sa.String(length=64), nullable=True),
                        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
                        sa.Column('family_id', sa.String(length=64), nullable=True), *_ts(), *_id())
        _idx('byoagent_oauth_requests', ['client_id', 'owner_id'])
        _idx('byoagent_oauth_requests', ['code_hash'], unique=True)
    if 'byoagent_oauth_grants' not in existing:
        op.create_table('byoagent_oauth_grants',
                        sa.Column('owner_id', sa.String(length=64), nullable=False),
                        sa.Column('client_id', sa.String(length=500), nullable=False),
                        sa.Column('agent_id', sa.String(length=64), nullable=False),
                        sa.Column('scopes', agora.core.db.JSONType(), nullable=False),
                        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
                        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True), *_ts(), *_id())
        _idx('byoagent_oauth_grants', ['owner_id', 'client_id', 'agent_id'])
    if 'byoagent_oauth_refresh' not in existing:
        op.create_table('byoagent_oauth_refresh',
                        sa.Column('token_hash', sa.String(length=64), nullable=False),
                        sa.Column('family_id', sa.String(length=64), nullable=False),
                        sa.Column('client_id', sa.String(length=500), nullable=False),
                        sa.Column('agent_id', sa.String(length=64), nullable=False),
                        sa.Column('owner_id', sa.String(length=64), nullable=False),
                        sa.Column('scopes', agora.core.db.JSONType(), nullable=False),
                        sa.Column('access_token_id', sa.String(length=64), nullable=True),
                        sa.Column('grant_id', sa.String(length=64), nullable=True),
                        sa.Column('grant_version', sa.Integer(), nullable=True),
                        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
                        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
                        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
                        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False), *_id())
        _idx('byoagent_oauth_refresh', ['token_hash'], unique=True)
        _idx('byoagent_oauth_refresh', ['family_id', 'client_id', 'agent_id', 'owner_id', 'grant_id'])


def _add_missing_columns(insp: sa.Inspector, existing: set[str]) -> None:
    def cols(t: str) -> set[str]:
        return {c['name'] for c in insp.get_columns(t)}

    tok = cols('byoagent_tokens')
    if 'oauth_grant_id' not in tok:
        op.add_column('byoagent_tokens', sa.Column('oauth_grant_id', sa.String(length=64), nullable=True))
        _idx('byoagent_tokens', ['oauth_grant_id'])
    if 'oauth_grant_version' not in tok:
        op.add_column('byoagent_tokens', sa.Column('oauth_grant_version', sa.Integer(), nullable=True))
    if 'byoagent_oauth_requests' in existing and 'family_id' not in cols('byoagent_oauth_requests'):
        op.add_column('byoagent_oauth_requests', sa.Column('family_id', sa.String(length=64), nullable=True))
    if 'byoagent_oauth_grants' in existing:
        g = cols('byoagent_oauth_grants')
        if 'version' not in g:
            op.add_column('byoagent_oauth_grants', sa.Column('version', sa.Integer(), server_default='1', nullable=False))
        if 'revoked_at' not in g:
            op.add_column('byoagent_oauth_grants', sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True))
    if 'byoagent_oauth_refresh' in existing:
        r = cols('byoagent_oauth_refresh')
        if 'grant_id' not in r:
            op.add_column('byoagent_oauth_refresh', sa.Column('grant_id', sa.String(length=64), nullable=True))
            _idx('byoagent_oauth_refresh', ['grant_id'])
        if 'grant_version' not in r:
            op.add_column('byoagent_oauth_refresh', sa.Column('grant_version', sa.Integer(), nullable=True))


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    existing = set(insp.get_table_names())
    _add_missing_columns(insp, existing)
    _create_missing(existing)


def downgrade() -> None:
    op.drop_index(op.f('ix_byoagent_tokens_oauth_grant_id'), table_name='byoagent_tokens')
    op.drop_column('byoagent_tokens', 'oauth_grant_version')
    op.drop_column('byoagent_tokens', 'oauth_grant_id')
    op.drop_index(op.f('ix_byoagent_oauth_refresh_grant_id'), table_name='byoagent_oauth_refresh')
    op.drop_column('byoagent_oauth_refresh', 'grant_version')
    op.drop_column('byoagent_oauth_refresh', 'grant_id')
    op.drop_column('byoagent_oauth_grants', 'revoked_at')
    op.drop_column('byoagent_oauth_grants', 'version')
    op.drop_column('byoagent_oauth_requests', 'family_id')
