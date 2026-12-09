"""Merge the groupsearch and round-3 heads; ONE membership record per (group, person).

The safety lane (d7e8f9a0b1c2) kept provenance in `groups_member_origins` (append-only, with `chosen`) and admin
removals in `groups_removals`; the groupsearch lane (a7c3e9f1d2b4) kept both in `groups_member_records` (one row per
group and person, with states member/left/removed/banned, invite-link id). The unified model keeps
`groups_member_records` as the single source of truth (it also holds bans and is race-safe through its unique
constraint) and adds `chosen` to it. This migration:

1. adds `groups_member_records.chosen` (derived for existing rows: created, invite and request joins are chosen);
2. moves each person's latest origin into the record when it describes their CURRENT membership (written no more than
   5 seconds before the join, the same test the runtime uses); an existing record keeps its `via`, and takes the
   origin's `chosen` only when both name the same way in;
3. moves every un-lifted removal into the record as state `removed` (a ban stays a ban; a person who is a member again
   stays a member);
4. drops `groups_member_origins` and `groups_removals`.

Downgrade recreates the two tables from the records (member rows -> origins, removed/banned -> removals) and drops
`chosen`; links between records and invite links are not representable there and are lost.

Revision ID: c4d5e6f7a8b9
Revises: f2a3b4c5d6e7, a7c3e9f1d2b4
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = ("f2a3b4c5d6e7", "a7c3e9f1d2b4")
branch_labels = None
depends_on = None

VIA_NEW = {"created": "created", "direct": "added", "invite": "invite", "join_request": "request", "system": "system"}
VIA_OLD = {v: k for k, v in VIA_NEW.items()}
CHOSEN_VIAS = ("created", "invite", "request")
STALE_AFTER_SECONDS = 5

records = sa.table(
    "groups_member_records",
    sa.column("id", sa.String), sa.column("group_id", sa.String), sa.column("user_id", sa.String),
    sa.column("state", sa.String), sa.column("via", sa.String), sa.column("by_user_id", sa.String),
    sa.column("link_id", sa.String), sa.column("acted_by", sa.String), sa.column("chosen", sa.Boolean),
    sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)),
)
origins = sa.table(
    "groups_member_origins",
    sa.column("id", sa.String), sa.column("group_id", sa.String), sa.column("user_id", sa.String),
    sa.column("via", sa.String), sa.column("by_user_id", sa.String), sa.column("chosen", sa.Boolean),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
removals = sa.table(
    "groups_removals",
    sa.column("id", sa.String), sa.column("group_id", sa.String), sa.column("user_id", sa.String),
    sa.column("removed_by", sa.String), sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("lifted_at", sa.DateTime(timezone=True)), sa.column("lifted_by", sa.String),
)
members = sa.table(
    "group_members",
    sa.column("group_id", sa.String), sa.column("user_id", sa.String), sa.column("joined_at", sa.DateTime(timezone=True)),
    sa.column("left_at", sa.DateTime(timezone=True)),
)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _now() -> datetime:
    return datetime.now(UTC)


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column("groups_member_records",
                  sa.Column("chosen", sa.Boolean(), server_default=sa.false(), nullable=False))
    bind.execute(records.update().where(records.c.via.in_(CHOSEN_VIAS)).values(chosen=True))

    active = {(r.group_id, r.user_id): r.joined_at for r in bind.execute(
        sa.select(members.c.group_id, members.c.user_id, members.c.joined_at).where(members.c.left_at.is_(None)))}
    existing = {(r.group_id, r.user_id): r for r in bind.execute(sa.select(records))}

    latest: dict[tuple[str, str], sa.Row] = {}
    for o in bind.execute(sa.select(origins).order_by(origins.c.created_at)):
        latest[(o.group_id, o.user_id)] = o  # ordered ascending: the last one wins
    for key, o in latest.items():
        joined, written = _aware(active.get(key)), _aware(o.created_at)
        if joined is None or written is None or (joined - written).total_seconds() > STALE_AFTER_SECONDS:
            continue  # not a member now, or the origin belongs to an earlier membership
        via = VIA_NEW.get(o.via, "unknown")
        rec = existing.get(key)
        if rec is None:
            bind.execute(records.insert().values(
                id=f"mr_{uuid.uuid4().hex}", group_id=key[0], user_id=key[1], state="member", via=via,
                by_user_id=o.by_user_id, link_id=None, acted_by=None, chosen=bool(o.chosen),
                created_at=o.created_at, updated_at=o.created_at))
            existing[key] = None  # mark as present
        elif rec.state == "member" and rec.via == via:
            bind.execute(records.update().where(records.c.id == rec.id).values(chosen=bool(o.chosen)))

    for r in bind.execute(sa.select(removals).where(removals.c.lifted_at.is_(None)).order_by(removals.c.created_at)):
        key = (r.group_id, r.user_id)
        if key in active:
            continue  # back in the group already: the membership stands
        rec_row = bind.execute(sa.select(records).where(records.c.group_id == key[0],
                                                        records.c.user_id == key[1])).first()
        if rec_row is None:
            bind.execute(records.insert().values(
                id=f"mr_{uuid.uuid4().hex}", group_id=key[0], user_id=key[1], state="removed", via="unknown",
                by_user_id=None, link_id=None, acted_by=r.removed_by, chosen=False,
                created_at=r.created_at, updated_at=r.created_at))
        elif rec_row.state != "banned":
            bind.execute(records.update().where(records.c.id == rec_row.id).values(
                state="removed", acted_by=r.removed_by, updated_at=_now()))

    op.drop_index(op.f("ix_groups_removals_user_id"), table_name="groups_removals")
    op.drop_index(op.f("ix_groups_removals_group_id"), table_name="groups_removals")
    op.drop_table("groups_removals")
    op.drop_index(op.f("ix_groups_member_origins_user_id"), table_name="groups_member_origins")
    op.drop_index(op.f("ix_groups_member_origins_group_id"), table_name="groups_member_origins")
    op.drop_index(op.f("ix_groups_member_origins_created_at"), table_name="groups_member_origins")
    op.drop_table("groups_member_origins")


def downgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "groups_member_origins",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("via", sa.String(length=24), nullable=False),
        sa.Column("by_user_id", sa.String(length=64), nullable=True),
        sa.Column("chosen", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_groups_member_origins_created_at"), "groups_member_origins", ["created_at"], unique=False)
    op.create_index(op.f("ix_groups_member_origins_group_id"), "groups_member_origins", ["group_id"], unique=False)
    op.create_index(op.f("ix_groups_member_origins_user_id"), "groups_member_origins", ["user_id"], unique=False)
    op.create_table(
        "groups_removals",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("removed_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lifted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lifted_by", sa.String(length=64), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_groups_removals_group_id"), "groups_removals", ["group_id"], unique=False)
    op.create_index(op.f("ix_groups_removals_user_id"), "groups_removals", ["user_id"], unique=False)
    for r in bind.execute(sa.select(records)):
        if r.state == "member" and r.via in VIA_OLD:
            bind.execute(origins.insert().values(
                id=f"mo_{uuid.uuid4().hex}", group_id=r.group_id, user_id=r.user_id, via=VIA_OLD[r.via],
                by_user_id=r.by_user_id, chosen=bool(r.chosen), created_at=r.updated_at or r.created_at or _now()))
        elif r.state in ("removed", "banned"):
            bind.execute(removals.insert().values(
                id=f"rm_{uuid.uuid4().hex}", group_id=r.group_id, user_id=r.user_id, removed_by=r.acted_by or "",
                created_at=r.updated_at or r.created_at or _now(), lifted_at=None, lifted_by=None))
    with op.batch_alter_table("groups_member_records") as b:
        b.drop_column("chosen")
