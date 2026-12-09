"""Group logic on top of agora.core.groups (which owns membership rows and chat-channel syncing)."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core import groups as core
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User
from agora.core.notify import notify

from . import discovery, states
from . import membership as ms
from .models import GroupInvite, GroupJoinRequest

DEFAULT_MAX_MEMBERS = 12
GUIDELINE_MIN = 5
HARD_MAX_MEMBERS = 50  # a configurable cap can be raised per group, but never above this
JOIN_RETRY_AFTER = timedelta(days=7)  # a declined join request can be repeated only after this (audit N14)
NOT_POSSIBLE = "this person can't be added to this group"
AI_POLICIES = ("humans_only", "read", "post")
ROLES = ("admin", "member")


def are_connected(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.requests.api import are_connected as fn
    except ImportError:
        return False  # without the requests module nobody is connected: invites then need join-request approval
    return bool(fn(db, a, b))


def _moderation_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="safety checks are unavailable; try again later")


def is_blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import is_blocked as fn
    except ImportError as exc:  # fail closed (audit M13): never treat "cannot check" as "not blocked"
        raise _moderation_unavailable() from exc
    return bool(fn(db, a, b))


def _check_text_ok(*texts: str) -> None:
    try:
        from agora.modules.moderation.api import check_text
    except ImportError as exc:
        raise _moderation_unavailable() from exc
    for t in texts:
        ok, reasons = check_text(t)
        if not ok:
            raise BadRequest("text not allowed: " + ", ".join(reasons))


def max_members(group: Group) -> int:
    return int((group.meta or {}).get("max_members", DEFAULT_MAX_MEMBERS))


def active_group(db: Session, group_id: str) -> Group:
    g = core.get_group(db, group_id)
    if g.status == "archived":
        raise Conflict("group is archived")
    return g


def _lock_group(db: Session, group_id: str) -> None:
    """Postgres: lock the group row until commit, so two joins cannot both count the same free seat (audit M3) and
    two admins cannot both pass the "another admin remains" check (Kimi M1).
    The count that follows runs after the lock, so under READ COMMITTED it sees the other join once it commits."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(Group.id).where(Group.id == group_id).with_for_update())


def _check_capacity(db: Session, group: Group, extra: int = 1) -> None:
    _lock_group(db, group.id)
    if len(core.member_ids(db, group.id)) + extra > max_members(group):
        raise Conflict(f"group is full (limit {max_members(group)})")


def _check_pair(db: Session, a: str, b: str) -> None:
    if is_blocked(db, a, b):
        raise Forbidden("not possible between these users")


def _user(db: Session, user_id: str) -> User:
    u = db.get(User, user_id)
    if u is None or u.status in ("banned", "deleted"):
        raise NotFound("user not found")
    return u


def create_group(db: Session, creator_id: str, name: str, description: str = "", kind: str = "study",
                 ai_policy: str = "humans_only", member_ids: list[str] | None = None, cap: int | None = None) -> Group:
    if ai_policy not in AI_POLICIES:
        raise BadRequest("invalid ai_policy")
    cap = cap or DEFAULT_MAX_MEMBERS
    if not 2 <= cap <= HARD_MAX_MEMBERS:
        raise BadRequest(f"max_members must be between 2 and {HARD_MAX_MEMBERS}")
    _check_text_ok(name, description)
    others = [m for m in dict.fromkeys(member_ids or []) if m != creator_id]
    if len(others) + 1 > cap:
        raise Conflict(f"group is full (limit {cap})")
    for uid in others:
        u = _user(db, uid)
        _check_pair(db, creator_id, uid)
        if not are_connected(db, creator_id, uid):
            raise Forbidden("you can only add people you are connected with; invite them or let them request to join")
        if u.is_agent and ai_policy == "humans_only":
            raise Forbidden("this group is humans-only")
    # Younger members are never added by someone else: they get an invite and join if they accept (audit N2).
    invitees = [uid for uid in others if ms.is_minor(db, uid)]
    added = [uid for uid in others if uid not in invitees]
    g = core.create_group(db, name, creator_id, added, description, kind, ai_policy, {"max_members": cap})
    states.record_join(db, g.id, creator_id, "created", by_user_id=creator_id)
    for uid in added:
        states.record_join(db, g.id, uid, "added", by_user_id=creator_id)
    for uid in invitees:
        ms.offer_invite(db, g, uid, creator_id)
    return g


def describe(db: Session, group: Group, viewer_id: str | None = None) -> dict[str, Any]:
    ids = core.member_ids(db, group.id)
    out = {
        "id": group.id, "name": group.name, "description": group.description, "kind": group.kind,
        "ai_policy": group.ai_policy, "status": group.status, "member_count": len(ids),
        "max_members": max_members(group), "created_by": group.created_by,
        # the group's chat channel (engine id; null without chat). Clients build their "Open in chat" link from it.
        "chat_channel_id": group.zulip_channel_id,
        "visibility": discovery.visibility_of(group),
        "size_note": None if GUIDELINE_MIN <= len(ids) <= DEFAULT_MAX_MEMBERS
        else f"Study groups work best with {GUIDELINE_MIN} to {DEFAULT_MAX_MEMBERS} people",
    }
    if viewer_id:
        m = core.membership(db, group.id, viewer_id)
        out["my_role"] = m.role if m else None
        out["my_state"] = "member" if m else states.state_of(db, group.id, viewer_id)
    return out


def list_members(db: Session, group_id: str, viewer_id: str | None = None) -> list[dict[str, Any]]:
    """With a viewer: members who blocked the viewer, or whom the viewer blocked, are left out (audit N14)."""
    hidden = ms.hidden_for(db, viewer_id) if viewer_id else set()
    rows = db.execute(
        select(GroupMember, User).join(User, User.id == GroupMember.user_id)
        .where(GroupMember.group_id == group_id, GroupMember.left_at.is_(None)).order_by(GroupMember.joined_at)
    ).all()
    return [{"user_id": u.id, "display_name": u.display_name, "role": m.role, "is_agent": u.is_agent,
             "joined_at": m.joined_at.isoformat() if m.joined_at else None} for m, u in rows if u.id not in hidden]


def update_group(db: Session, group: Group, name: str | None, description: str | None, cap: int | None,
                 visibility: str | None = None) -> Group:
    _check_text_ok(*(t for t in (name, description) if t))
    if visibility is not None:
        discovery.set_visibility(group, visibility)
    if name:
        group.name = name
    if description is not None:
        group.description = description
    if cap is not None:
        if not len(core.member_ids(db, group.id)) <= cap <= HARD_MAX_MEMBERS:
            raise BadRequest("max_members is below the current member count or above the hard limit")
        group.meta = {**(group.meta or {}), "max_members": cap}
    events.publish(db, "group.updated", {"group_id": group.id})
    return group


def set_ai_policy(db: Session, group: Group, policy: str) -> Group:
    if policy not in AI_POLICIES:
        raise BadRequest("invalid ai_policy")
    group.ai_policy = policy
    if policy == "humans_only":  # AI agents leave at once
        agents = [i for i in core.member_ids(db, group.id) if i not in set(core.member_ids(db, group.id, humans_only=True))]
        for uid in agents:
            core.remove_member(db, group.id, uid)
    events.publish(db, "group.ai_policy_changed", {"group_id": group.id, "ai_policy": policy})
    return group


def invite(db: Session, group: Group, inviter_id: str, user_id: str) -> GroupInvite:
    if group.status == "archived":
        raise Conflict("group is archived")
    u = _user(db, user_id)
    if core.is_member(db, group.id, user_id):
        raise Conflict("already a member")
    states.refuse_if_banned(db, group.id, user_id)
    if states.was_removed(db, group.id, user_id) and _active_role(db, group.id, inviter_id) != "admin":
        raise Forbidden("this person was removed from the group: only a group admin can invite them back")
    _check_pair(db, inviter_id, user_id)
    own_agent = u.is_agent and u.owner_user_id == inviter_id  # W3-DEF-31: an agent cannot "connect"; its owner vouches
    if not own_agent and not are_connected(db, inviter_id, user_id):
        raise Forbidden("you can only invite people you are connected with; they can request to join instead")
    if u.is_agent and group.ai_policy == "humans_only":
        raise Forbidden("this group is humans-only")
    if ms.blocked_by_a_member(db, group.id, user_id):
        raise Forbidden(NOT_POSSIBLE)
    _check_capacity(db, group)
    existing = db.execute(select(GroupInvite).where(GroupInvite.group_id == group.id, GroupInvite.user_id == user_id,
                                                    GroupInvite.status == "pending")).scalar_one_or_none()
    if existing:
        return existing
    inv = GroupInvite(group_id=group.id, user_id=user_id, invited_by=inviter_id)
    db.add(inv)
    db.flush()
    notify(db, u.owner_user_id if u.is_agent and u.owner_user_id else user_id, "group_invite",
           f"Invitation to {group.name}", "", {"invite_id": inv.id, "group_id": group.id})
    events.publish(db, "group.invited", {"group_id": group.id, "user_id": user_id, "invited_by": inviter_id})
    return inv


def _invite_for(db: Session, invite_id: str, actor_id: str) -> GroupInvite:
    inv = db.get(GroupInvite, invite_id)
    if inv is None:
        raise NotFound("invite not found")
    invitee = db.get(User, inv.user_id)
    allowed = {inv.user_id} | ({invitee.owner_user_id} if invitee and invitee.is_agent and invitee.owner_user_id else set())
    if actor_id not in allowed:
        raise NotFound("invite not found")  # do not reveal other people's invites
    if inv.status != "pending":
        raise Conflict(f"invite already {inv.status}")
    return inv


def accept_invite(db: Session, invite_id: str, actor_id: str) -> GroupInvite:
    inv = _invite_for(db, invite_id, actor_id)
    group = active_group(db, inv.group_id)
    states.refuse_if_banned(db, group.id, inv.user_id)
    if states.was_removed(db, group.id, inv.user_id) and _active_role(db, group.id, inv.invited_by) != "admin":
        raise Forbidden("only a group admin can invite back someone who was removed")
    if ms.blocked_by_a_member(db, group.id, inv.user_id):
        raise Forbidden(NOT_POSSIBLE)
    _check_capacity(db, group)
    core.add_member(db, group.id, inv.user_id)
    # the member record moves to "member": this also lifts an earlier removal (an admin invited them back)
    states.record_join(db, group.id, inv.user_id, "invite", by_user_id=inv.invited_by)
    inv.status, inv.decided_at = "accepted", utcnow()
    return inv


def decline_invite(db: Session, invite_id: str, actor_id: str) -> GroupInvite:
    inv = _invite_for(db, invite_id, actor_id)
    inv.status, inv.decided_at = "declined", utcnow()
    return inv


def revoke_invite(db: Session, group_id: str, invite_id: str) -> GroupInvite:
    inv = db.get(GroupInvite, invite_id)
    if inv is None or inv.group_id != group_id or inv.status != "pending":
        raise NotFound("invite not found")
    inv.status, inv.decided_at = "revoked", utcnow()
    return inv


def request_join(db: Session, group_id: str, user_id: str, note: str = "") -> GroupJoinRequest:
    group = core.get_group(db, group_id)
    if group.status == "archived" or group.kind in ("interview",):
        raise NotFound("group not found")
    u = _user(db, user_id)
    if u.is_agent:
        raise Forbidden("AI agents cannot request to join; a human must invite them")
    if core.is_member(db, group_id, user_id):
        raise Conflict("already a member")
    if states.is_banned(db, group_id, user_id):
        raise NotFound("group not found")
    for admin_id in _admin_ids(db, group_id):
        if is_blocked(db, user_id, admin_id):
            raise NotFound("group not found")
    if ms.blocked_by_a_member(db, group_id, user_id):
        raise NotFound("group not found")  # same answer as a hidden group: the block is not revealed
    _check_text_ok(note)
    existing = db.execute(select(GroupJoinRequest).where(
        GroupJoinRequest.group_id == group_id, GroupJoinRequest.user_id == user_id,
        GroupJoinRequest.status == "pending")).scalar_one_or_none()
    if existing:
        return existing
    last_no = db.execute(select(GroupJoinRequest.created_at).where(
        GroupJoinRequest.group_id == group_id, GroupJoinRequest.user_id == user_id,
        GroupJoinRequest.status == "declined").order_by(GroupJoinRequest.created_at.desc()).limit(1)).scalar()
    if last_no is not None and ms._aware(last_no) > utcnow() - JOIN_RETRY_AFTER:
        raise Conflict("your last request to join was declined; you can ask again later")
    req = GroupJoinRequest(group_id=group_id, user_id=user_id, note=note[:500])
    db.add(req)
    db.flush()
    for admin_id in _admin_ids(db, group_id):
        notify(db, admin_id, "group_join_request", f"Join request for {group.name}", "", {"group_id": group_id, "request_id": req.id})
    events.publish(db, "group.join_requested", {"group_id": group_id, "user_id": user_id})
    return req


def _admin_ids(db: Session, group_id: str) -> list[str]:
    return list(db.execute(select(GroupMember.user_id).where(
        GroupMember.group_id == group_id, GroupMember.role == "admin", GroupMember.left_at.is_(None))).scalars().all())


def list_join_requests(db: Session, group_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(GroupJoinRequest, User).join(User, User.id == GroupJoinRequest.user_id).where(
        GroupJoinRequest.group_id == group_id, GroupJoinRequest.status == "pending")).all()
    return [{"id": r.id, "user_id": u.id, "display_name": u.display_name, "note": r.note,
             "created_at": r.created_at.isoformat(), "was_removed": states.was_removed(db, group_id, u.id)}
            for r, u in rows]


def decide_join(db: Session, group_id: str, request_id: str, admin_id: str, approve: bool) -> GroupJoinRequest:
    req = db.get(GroupJoinRequest, request_id)
    if req is None or req.group_id != group_id:
        raise NotFound("request not found")
    if req.status != "pending":
        raise Conflict(f"request already {req.status}")
    group = active_group(db, group_id)
    if approve:
        _check_pair(db, admin_id, req.user_id)
        states.refuse_if_banned(db, group_id, req.user_id)
        if ms.blocked_by_a_member(db, group_id, req.user_id):
            raise Forbidden(NOT_POSSIBLE)
        _check_capacity(db, group)
        core.add_member(db, group_id, req.user_id)  # admin approval replaces the connection requirement
        # an admin letting a removed member back in: the record moves from "removed" to "member"
        states.record_join(db, group_id, req.user_id, "request", by_user_id=admin_id)
        notify(db, req.user_id, "group_join_approved", f"You joined {group.name}", "", {"group_id": group_id})
    req.status, req.decided_by = ("approved" if approve else "declined"), admin_id
    return req


def _active_role(db: Session, group_id: str, user_id: str) -> str | None:
    """The member's current role read straight from the database (not a possibly stale ORM object)."""
    return db.execute(select(GroupMember.role).where(
        GroupMember.group_id == group_id, GroupMember.user_id == user_id, GroupMember.left_at.is_(None))).scalar()


def _require_admin_now(db: Session, group_id: str, actor_id: str | None) -> None:
    """Re-check, under the group lock, that the actor is still an admin (another admin may have just demoted or
    removed them after the route's own check)."""
    if actor_id is not None and _active_role(db, group_id, actor_id) != "admin":
        raise Forbidden("group admins only")


def leave(db: Session, group: Group, user_id: str) -> None:
    _lock_group(db, group.id)  # serialise admin transitions so the last two admins cannot both leave (audit M1)
    role = _active_role(db, group.id, user_id)
    if role is None:
        raise Forbidden("not a member of this group")
    if role == "admin" and _admin_ids(db, group.id) == [user_id] and len(core.member_ids(db, group.id)) > 1:
        raise Conflict("you are the only admin: promote another member or archive the group first")
    core.remove_member(db, group.id, user_id)
    states.record_exit(db, group.id, user_id, "left")


def remove(db: Session, group: Group, admin_id: str, user_id: str) -> None:
    if user_id == admin_id:
        raise BadRequest("use leave to remove yourself")
    _lock_group(db, group.id)  # two admins removing each other at once must not leave the group with none
    _require_admin_now(db, group.id, admin_id)
    if _active_role(db, group.id, user_id) is None:
        raise NotFound("member not found")
    core.remove_member(db, group.id, user_id)
    # remembered: only an admin can bring them back (audit N14)
    states.record_exit(db, group.id, user_id, "removed", acted_by=admin_id)


def change_role(db: Session, group: Group, user_id: str, role: str, actor_id: str | None = None) -> GroupMember:
    if role not in ROLES:
        raise BadRequest("invalid role")
    _lock_group(db, group.id)  # two admins demoting each other at once must not leave the group with none
    _require_admin_now(db, group.id, actor_id)
    current = _active_role(db, group.id, user_id)
    if current is None:
        raise NotFound("member not found")
    u = db.get(User, user_id)
    if role == "admin" and u and u.is_agent:
        raise Forbidden("AI agents cannot be group admins")
    if current == "admin" and role != "admin" and _admin_ids(db, group.id) == [user_id]:
        raise Conflict("a group needs at least one admin")
    target = core.membership(db, group.id, user_id)
    if target is None:
        raise NotFound("member not found")
    db.refresh(target)  # the route may have loaded this row before the lock: work on the committed state
    target.role = role
    events.publish(db, "group.role_changed", {"group_id": group.id, "user_id": user_id, "role": role})
    return target


def archive(db: Session, group: Group) -> Group:
    group.status = "archived"
    events.publish(db, "group.archived", {"group_id": group.id})
    return group
