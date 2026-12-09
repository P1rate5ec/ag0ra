"""Membership states and provenance: the single source of truth (Kimi M10, third-pass N2 and N14).

A person's state towards a group, strongest first: banned > member > invited > pending > removed > none.
`groups_member_records` (one row per group and person) remembers how the current or last membership started
(`via`, `by_user_id`, `link_id`, `chosen`) and how it ended (left, removed, banned), so removals are not forgotten and
the rule for younger members (moderation/teen.py, via `origin`) can tell a membership the person chose from one made
for them. `provenance` adds `vetted` (an admin, the creator or an inviter picked this person; a link holder was not).

Provenance vocabulary: created | added (put in by the creator or another module) | invite (direct invite or invite
link; `link_id` set for links) | request (own join request, admin approved) | system (added by another module, e.g. an
AI room or interview) | unknown. The safety lane's older names are accepted on write: direct -> added,
join_request -> request.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import events
from agora.core import groups as core
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User

from .models import GroupInvite, GroupJoinRequest, GroupMemberRecord

STATES = ("banned", "member", "invited", "pending", "removed", "none")
VIAS = ("created", "added", "invite", "request", "system", "unknown")
VIA_ALIASES = {"direct": "added", "join_request": "request"}
# The member took the step themselves: created the group, accepted an invite or redeemed a link, or their own join
# request was approved. Callers may override (an AI room counts the creator's own agent as chosen).
CHOSEN_VIAS = ("created", "invite", "request")
# How long after the record was written a membership may start and still be "the same" membership (a module that
# removes and re-adds through core directly leaves an older record behind; such a record never describes the new join).
STALE_AFTER_SECONDS = 5


def get_record(db: Session, group_id: str, user_id: str) -> GroupMemberRecord | None:
    return db.execute(select(GroupMemberRecord).where(GroupMemberRecord.group_id == group_id,
                                                      GroupMemberRecord.user_id == user_id)).scalar_one_or_none()


def _upsert(db: Session, group_id: str, user_id: str, **values: Any) -> GroupMemberRecord:
    """One row per (group, user). Two first-time writers race on the unique constraint: the loser re-reads."""
    row = get_record(db, group_id, user_id)
    if row is None:
        row = GroupMemberRecord(group_id=group_id, user_id=user_id, **values)
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            return row
        except IntegrityError:
            row = get_record(db, group_id, user_id)
            if row is None:
                raise
    for k, v in values.items():
        setattr(row, k, v)
    db.flush()
    return row


def record_join(db: Session, group_id: str, user_id: str, via: str, by_user_id: str | None = None,
                link_id: str | None = None, chosen: bool | None = None) -> GroupMemberRecord:
    """Call right AFTER core.add_member. Moves the record to "member" (which also lifts an earlier removal: callers
    must only re-admit a removed person on an admin's say, see service.py) and overwrites the provenance."""
    via = VIA_ALIASES.get(via, via)
    if via not in VIAS:
        raise ValueError(f"unknown provenance {via!r}")
    if chosen is None:
        chosen = via in CHOSEN_VIAS
    # updated_at is set explicitly: an identical re-join must still refresh it (see `_current`)
    return _upsert(db, group_id, user_id, state="member", via=via, by_user_id=by_user_id, link_id=link_id,
                   chosen=bool(chosen), acted_by=None, updated_at=utcnow())


def record_exit(db: Session, group_id: str, user_id: str, state: str, acted_by: str | None = None) -> None:
    if state not in ("left", "removed", "banned"):
        raise ValueError(state)
    row = get_record(db, group_id, user_id)
    if row is not None and row.state == "banned" and state != "banned":
        return  # leaving never lifts a ban
    _upsert(db, group_id, user_id, state=state, acted_by=acted_by)


def is_banned(db: Session, group_id: str, user_id: str) -> bool:
    row = get_record(db, group_id, user_id)
    return row is not None and row.state == "banned"


def was_removed(db: Session, group_id: str, user_id: str) -> bool:
    row = get_record(db, group_id, user_id)
    return row is not None and row.state in ("removed", "banned")


def refuse_if_banned(db: Session, group_id: str, user_id: str) -> None:
    if is_banned(db, group_id, user_id):
        raise Forbidden("this person cannot join this group")


def state_of(db: Session, group_id: str, user_id: str) -> str:
    """The viewer's own state towards a group (see module docstring)."""
    if is_banned(db, group_id, user_id):
        return "banned"
    if core.is_member(db, group_id, user_id):
        return "member"
    if db.execute(select(GroupInvite.id).where(GroupInvite.group_id == group_id, GroupInvite.user_id == user_id,
                                               GroupInvite.status == "pending")).first():
        return "invited"
    if db.execute(select(GroupJoinRequest.id).where(GroupJoinRequest.group_id == group_id,
                                                    GroupJoinRequest.user_id == user_id,
                                                    GroupJoinRequest.status == "pending")).first():
        return "pending"
    return "removed" if was_removed(db, group_id, user_id) else "none"


def _aware(dt: Any) -> Any:
    from datetime import UTC

    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _current(db: Session, group_id: str, user_id: str) -> tuple[GroupMember, GroupMemberRecord | None] | None:
    """(active membership, its record) or None when not a member. The record is None when it does not describe this
    membership: missing, not in state "member", or written well before the membership began."""
    m = core.membership(db, group_id, user_id)
    if m is None:
        return None
    row = get_record(db, group_id, user_id)
    if row is None or row.state != "member":
        return m, None
    joined, written = _aware(m.joined_at), _aware(row.updated_at or row.created_at)
    if joined is not None and written is not None and (joined - written).total_seconds() > STALE_AFTER_SECONDS:
        return m, None
    return m, row


def origin(db: Session, group_id: str, user_id: str) -> dict[str, Any] | None:
    """For the rule for younger members: {via, by_user_id, chosen, link, joined_at} of the CURRENT membership, or None
    (not a member, or no record of how it began: such memberships never count)."""
    cur = _current(db, group_id, user_id)
    if cur is None or cur[1] is None:
        return None
    m, row = cur
    return {"via": row.via, "by_user_id": row.by_user_id, "chosen": bool(row.chosen), "link": row.link_id is not None,
            "joined_at": m.joined_at}


def provenance(db: Session, group_id: str, user_id: str) -> dict[str, Any] | None:
    """How the person's current membership started, or None when they are not a member.
    `vetted` is False for a self-service join through a shareable link (anyone holding the link could use it); the
    creator, people the creator added, direct invites and admin-approved requests are vetted. Memberships made by
    other modules straight through core (interviews, rooms) have no record: via "unknown", vetted False."""
    cur = _current(db, group_id, user_id)
    if cur is None:
        return None
    row = cur[1]
    if row is None:
        return {"via": "unknown", "by_user_id": None, "link": False, "vetted": False}
    link = row.link_id is not None
    vetted = row.via in ("created", "added", "request") or (row.via == "invite" and not link)
    return {"via": row.via, "by_user_id": row.by_user_id, "link": link, "vetted": vetted}


def my_states(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Every group the person has a state with (member, invited, pending, removed, banned), with its name.
    Archived groups are left out."""
    ids: set[str] = {g.id for g in core.groups_of(db, user_id)}
    ids |= set(db.execute(select(GroupInvite.group_id).where(GroupInvite.user_id == user_id,
                                                             GroupInvite.status == "pending")).scalars())
    ids |= set(db.execute(select(GroupJoinRequest.group_id).where(GroupJoinRequest.user_id == user_id,
                                                                  GroupJoinRequest.status == "pending")).scalars())
    ids |= set(db.execute(select(GroupMemberRecord.group_id).where(
        GroupMemberRecord.user_id == user_id, GroupMemberRecord.state.in_(("removed", "banned")))).scalars())
    if not ids:
        return []
    groups = db.execute(select(Group).where(Group.id.in_(ids), Group.status != "archived")).scalars().all()
    out = [{"group_id": g.id, "group_name": g.name, "state": state_of(db, g.id, user_id)} for g in groups]
    order = {s: i for i, s in enumerate(STATES)}
    return sorted(out, key=lambda r: (order[r["state"]], r["group_name"].lower()))


# ---------------------------------------------------------------- bans (admins only; routes check the role)
def ban(db: Session, group: Group, admin_id: str, user_id: str) -> GroupMemberRecord:
    from .service import _lock_group, _require_admin_now

    if user_id == admin_id:
        raise BadRequest("you cannot ban yourself")
    if db.get(User, user_id) is None:
        raise NotFound("user not found")
    _lock_group(db, group.id)
    _require_admin_now(db, group.id, admin_id)
    m = core.membership(db, group.id, user_id)
    if m is not None and m.role == "admin":
        raise Conflict("make this admin a member first, then ban them")
    if m is not None:
        core.remove_member(db, group.id, user_id)
    now = utcnow()
    for inv in db.execute(select(GroupInvite).where(GroupInvite.group_id == group.id, GroupInvite.user_id == user_id,
                                                    GroupInvite.status == "pending")).scalars():
        inv.status, inv.decided_at = "revoked", now
    for req in db.execute(select(GroupJoinRequest).where(GroupJoinRequest.group_id == group.id,
                                                         GroupJoinRequest.user_id == user_id,
                                                         GroupJoinRequest.status == "pending")).scalars():
        req.status, req.decided_by = "declined", admin_id
    row = _upsert(db, group.id, user_id, state="banned", acted_by=admin_id)
    events.publish(db, "group.member_banned", {"group_id": group.id, "user_id": user_id})
    return row


def unban(db: Session, group_id: str, user_id: str) -> GroupMemberRecord:
    row = get_record(db, group_id, user_id)
    if row is None or row.state != "banned":
        raise NotFound("not banned")
    row.state = "removed"  # still remembered as removed: only an admin can invite them back
    db.flush()
    events.publish(db, "group.member_unbanned", {"group_id": group_id, "user_id": user_id})
    return row


def list_bans(db: Session, group_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(GroupMemberRecord, User).join(User, User.id == GroupMemberRecord.user_id).where(
        GroupMemberRecord.group_id == group_id, GroupMemberRecord.state == "banned")
        .order_by(GroupMemberRecord.updated_at.desc())).all()
    return [{"user_id": u.id, "display_name": u.display_name, "banned_by": r.acted_by,
             "banned_at": r.updated_at.isoformat() if r.updated_at else None} for r, u in rows]


def blocked_with_a_member(db: Session, group_id: str, user_id: str) -> bool:
    """True when the person blocked, or is blocked by, any current member (fails closed: see service.is_blocked)."""
    from .service import is_blocked

    ids = db.execute(select(GroupMember.user_id).where(GroupMember.group_id == group_id,
                                                       GroupMember.left_at.is_(None))).scalars().all()
    return any(is_blocked(db, user_id, other) for other in ids if other != user_id)


# ---------------------------------------------------------------- account deletion and export
def erase_user(db: Session, user_id: str) -> None:
    """Account deletion: drop the person's own rows in this module's tables and forget them as inviter or actor.
    (Their membership rows are handled by core.groups.erase_user.)"""
    from sqlalchemy import delete
    from sqlalchemy import update as sa_update

    from .models import GroupInviteLink

    db.execute(delete(GroupMemberRecord).where(GroupMemberRecord.user_id == user_id))
    db.execute(sa_update(GroupMemberRecord).where(GroupMemberRecord.by_user_id == user_id).values(by_user_id=None))
    db.execute(sa_update(GroupMemberRecord).where(GroupMemberRecord.acted_by == user_id).values(acted_by=None))
    db.execute(delete(GroupInvite).where(GroupInvite.user_id == user_id))
    db.execute(sa_update(GroupInvite).where(GroupInvite.invited_by == user_id).values(invited_by=""))
    db.execute(delete(GroupJoinRequest).where(GroupJoinRequest.user_id == user_id))
    db.execute(sa_update(GroupJoinRequest).where(GroupJoinRequest.decided_by == user_id).values(decided_by=None))
    # their links stop working at once and no longer name them
    db.execute(sa_update(GroupInviteLink).where(GroupInviteLink.created_by == user_id, GroupInviteLink.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
    db.execute(sa_update(GroupInviteLink).where(GroupInviteLink.created_by == user_id).values(created_by=""))
    db.execute(sa_update(GroupInviteLink).where(GroupInviteLink.revoked_by == user_id).values(revoked_by=None))
    db.flush()


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """The person's own group states and how they joined (no other members' data)."""
    rows = db.execute(select(GroupMemberRecord).where(GroupMemberRecord.user_id == user_id)).scalars().all()
    return {"memberships": my_states(db, user_id),
            "records": [{"group_id": r.group_id, "state": r.state, "via": r.via,
                         "joined_by_link": r.link_id is not None} for r in rows]}
