"""Integrations: unverified flag on connections and works, claim bookkeeping, daily sync quota.

Works imported through the self-service identity claim (pasted ORCID iD or picked OpenAlex author page, no ORCID
sign-in) are stored and shown as unverified. The flag is TRUE unless the row comes from a verified source
(orcid/openalex) AND its account is the member's signed-in ORCID iD (`users.orcid`); the column defaults to true
(fails closed) and the upgrade backfills existing rows by that rule: verified orcid/openalex connections (and their
works) become false, everything else (other accounts, crossref, semanticscholar, arxiv, zotero, github, ...) stays true.

Also: `linked_orcid` (the ORCID iD tied to a claim), a partial unique index allowing one unverified ORCID/OpenAlex
connection per member (race-safe "one claim" rule; existing duplicates are reduced to the oldest first), the author
display name on connections, and `integrations_sync_quota` (per-member daily sync cap).

Revision ID: b7c3d9e1f4a2
Revises: 9f4b2d7c1e85
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c3d9e1f4a2"
down_revision = "9f4b2d7c1e85"
branch_labels = None
depends_on = None

CLAIM_WHERE = sa.text("unverified AND source IN ('orcid', 'openalex')")
CLAIM_SOURCES = ("orcid", "openalex")

works = sa.table("integrations_works", sa.column("user_id", sa.String), sa.column("source", sa.String),
                 sa.column("unverified", sa.Boolean))
conns = sa.table("integrations_connections", sa.column("id", sa.String), sa.column("user_id", sa.String),
                 sa.column("source", sa.String), sa.column("account_id", sa.String), sa.column("unverified", sa.Boolean),
                 sa.column("created_at", sa.DateTime))
users = sa.table("users", sa.column("id", sa.String), sa.column("orcid", sa.String))


def _backfill(bind: sa.engine.Connection) -> None:
    # Verified: a verified source whose account is the member's signed-in ORCID iD. (users.orcid is written from the
    # identity provider's claim in canonical form; service.connect stores canonical account ids.)
    signed = sa.select(users.c.id).where(users.c.id == conns.c.user_id, users.c.orcid.is_not(None),
                                         users.c.orcid == conns.c.account_id)
    bind.execute(sa.update(conns).where(conns.c.source.in_(CLAIM_SOURCES), sa.exists(signed))
                 .values(unverified=sa.false()))
    ok = sa.select(conns.c.id).where(conns.c.user_id == works.c.user_id, conns.c.source == works.c.source,
                                     conns.c.unverified == sa.false())
    bind.execute(sa.update(works).where(sa.exists(ok)).values(unverified=sa.false()))
    # The partial unique index allows one unverified orcid/openalex connection per member: keep the oldest claim,
    # remove later ones with their works (the code has never allowed two different claims; this only guards data).
    rows = bind.execute(sa.select(conns.c.id, conns.c.user_id, conns.c.source)
                        .where(conns.c.unverified == sa.true(), conns.c.source.in_(CLAIM_SOURCES))
                        .order_by(conns.c.user_id, conns.c.created_at, conns.c.id)).all()
    kept: set[str] = set()
    for cid, uid, source in rows:
        if uid not in kept:
            kept.add(uid)
            continue
        bind.execute(sa.delete(works).where(works.c.user_id == uid, works.c.source == source))
        bind.execute(sa.delete(conns).where(conns.c.id == cid))


def upgrade() -> None:
    op.add_column("integrations_works", sa.Column("unverified", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("integrations_connections",
                  sa.Column("unverified", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("integrations_connections",
                  sa.Column("display_name", sa.String(length=200), nullable=False, server_default=""))
    op.add_column("integrations_connections", sa.Column("linked_orcid", sa.String(length=32), nullable=True))
    op.create_index("ix_integrations_connections_linked_orcid", "integrations_connections", ["linked_orcid"])
    _backfill(op.get_bind())
    op.create_index("uq_integrations_one_claim", "integrations_connections", ["user_id"], unique=True,
                    sqlite_where=CLAIM_WHERE, postgresql_where=CLAIM_WHERE)
    op.create_table(
        "integrations_sync_quota",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("day", sa.String(length=10), nullable=False),
        sa.Column("syncs", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_integrations_sync_quota"),
    )


def downgrade() -> None:
    op.drop_table("integrations_sync_quota")
    op.drop_index("uq_integrations_one_claim", table_name="integrations_connections")
    op.drop_index("ix_integrations_connections_linked_orcid", table_name="integrations_connections")
    op.drop_column("integrations_connections", "linked_orcid")
    op.drop_column("integrations_connections", "display_name")
    op.drop_column("integrations_connections", "unverified")
    op.drop_column("integrations_works", "unverified")
