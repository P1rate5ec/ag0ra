"""Group helpers shared by every module. HTTP routes for groups live in agora.modules.groups."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import events, sideeffects
from .bridge import get_chat_bridge
from .errors import Forbidden, NotFound
from .ids import utcnow
from .models import Group, GroupMember, User


def _zulip_ids(db: Session, user_ids: list[str]) -> list[str]:
    rows = db.execute(select(User.zulip_user_id).where(User.id.in_(user_ids))).scalars().all()
    return [z for z in rows if z]


def create_group(
    db: Session, name: str, creator_id: str, member_ids: list[str] | None = None, description: str = "",
    kind: str = "study", ai_policy: str = "humans_only", meta: dict | None = None,
) -> Group:
    members = list(dict.fromkeys([creator_id, *(member_ids or [])]))
    channel_id = get_chat_bridge().create_private_channel(name, _zulip_ids(db, members), description)
    group = Group(name=name, description=description, zulip_channel_id=channel_id, created_by=creator_id,
                  kind=kind, ai_policy=ai_policy, meta=meta or {})
    db.add(group)
    db.flush()
    for uid in members:
        db.add(GroupMember(group_id=group.id, user_id=uid, role="admin" if uid == creator_id else "member"))
    db.flush()
    events.publish(db, "group.created", {"group_id": group.id, "member_ids": members, "kind": kind})
    return group


def get_group(db: Session, group_id: str) -> Group:
    group = db.get(Group, group_id)
    if group is None:
        raise NotFound("group not found")
    return group


def membership(db: Session, group_id: str, user_id: str) -> GroupMember | None:
    return db.execute(
        select(GroupMember).where(GroupMember.group_id == group_id, GroupMember.user_id == user_id, GroupMember.left_at.is_(None))
    ).scalar_one_or_none()


def is_member(db: Session, group_id: str, user_id: str) -> bool:
    return membership(db, group_id, user_id) is not None


def require_member(db: Session, group_id: str, user_id: str) -> GroupMember:
    m = membership(db, group_id, user_id)
    if m is None:
        raise Forbidden("not a member of this group")
    return m


def require_group_admin(db: Session, group_id: str, user_id: str) -> GroupMember:
    m = require_member(db, group_id, user_id)
    if m.role != "admin":
        raise Forbidden("group admins only")
    return m


def member_ids(db: Session, group_id: str, humans_only: bool = False) -> list[str]:
    stmt = select(GroupMember.user_id).where(GroupMember.group_id == group_id, GroupMember.left_at.is_(None))
    ids = list(db.execute(stmt).scalars().all())
    if humans_only and ids:
        agents = set(db.execute(select(User.id).where(User.id.in_(ids), User.is_agent.is_(True))).scalars().all())
        ids = [i for i in ids if i not in agents]
    return ids


def groups_of(db: Session, user_id: str) -> list[Group]:
    stmt = (select(Group).join(GroupMember, GroupMember.group_id == Group.id)
            .where(GroupMember.user_id == user_id, GroupMember.left_at.is_(None)))
    return list(db.execute(stmt).scalars().all())


def add_member(db: Session, group_id: str, user_id: str, role: str = "member") -> GroupMember:
    """Idempotent: a member who is already in (or joins concurrently) gets the existing row back. The partial unique
    index `uq_group_members_active` allows one active row per (group, user); the loser of a race catches the
    IntegrityError inside a SAVEPOINT and returns the winner's row (audit M1). The chat channel change runs after
    commit through the side-effect outbox (audit H2), so a rolled-back join never adds anyone to the channel."""
    group = get_group(db, group_id)
    existing = membership(db, group_id, user_id)
    if existing:
        return existing
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if user.is_agent and group.ai_policy == "humans_only":
        raise Forbidden("this group is humans-only")
    m = GroupMember(group_id=group_id, user_id=user_id, role=role)
    try:
        with db.begin_nested():
            db.add(m)
            db.flush()
    except IntegrityError:
        existing = membership(db, group_id, user_id)
        if existing is None:
            raise
        return existing
    if group.zulip_channel_id and user.zulip_user_id:
        _enqueue_chat_sync(db, CHAT_ADD, group, user)
    events.publish(db, "group.member_joined", {"group_id": group_id, "user_id": user_id})
    return m


def remove_member(db: Session, group_id: str, user_id: str) -> None:
    group = get_group(db, group_id)
    m = membership(db, group_id, user_id)
    if m is None:
        return
    m.left_at = utcnow()
    user = db.get(User, user_id)
    if group.zulip_channel_id and user and user.zulip_user_id:
        _enqueue_chat_sync(db, CHAT_REMOVE, group, user)
    events.publish(db, "group.member_left", {"group_id": group_id, "user_id": user_id})


# Chat channel membership changes run after commit (agora.core.sideeffects). The kind records the intent at enqueue
# time (chat.status reads pending/dead adds), but the handler decides add vs remove from Agora's membership WHEN IT
# RUNS (like reconcile.sync_group_channel): a delayed add retried after a successful leave removes instead of putting
# the ex-member back (review finding 2). One open row per (group, user) key: a newer intent supersedes older pending
# or dead rows, so the newest intent is the one that runs next. Both engine calls are idempotent.
CHAT_ADD = "chat.add_channel_members"
CHAT_REMOVE = "chat.remove_channel_members"


def chat_sync_key(group_id: str, user_id: str) -> str:
    return f"chat.member:{group_id}:{user_id}"


def _enqueue_chat_sync(db: Session, kind: str, group: Group, user: User) -> None:
    from sqlalchemy import update

    key = chat_sync_key(group.id, user.id)
    db.flush()
    db.execute(update(sideeffects.SideEffect)
               .where(sideeffects.SideEffect.key == key, sideeffects.SideEffect.status.in_(("pending", "dead")))
               .values(status="done", done_at=utcnow(), last_error="superseded")
               .execution_options(synchronize_session="fetch"))
    sideeffects.enqueue(db, kind, {"group_id": group.id, "user_id": user.id, "channel_id": group.zulip_channel_id,
                                   "zulip_user_ids": [user.zulip_user_id]}, key=key)


def _chat_sync(db: Session, kind: str, payload: dict) -> None:
    group_id, user_id = payload.get("group_id"), payload.get("user_id")
    chat = get_chat_bridge()
    if not group_id or not user_id:  # rows queued before review finding 2: no membership to check, run as queued
        fn = chat.add_channel_members if kind == CHAT_ADD else chat.remove_channel_members
        fn(payload["channel_id"], list(payload["zulip_user_ids"]))
        return
    group = db.get(Group, group_id)
    channel_id = (group.zulip_channel_id if group else None) or payload.get("channel_id")
    user = db.get(User, user_id)
    zulip_ids = [user.zulip_user_id] if user is not None and user.zulip_user_id else list(payload.get("zulip_user_ids") or [])
    if not channel_id or not zulip_ids:
        return
    if group is not None and membership(db, group_id, user_id) is not None:
        chat.add_channel_members(channel_id, zulip_ids)
    else:
        chat.remove_channel_members(channel_id, zulip_ids)


@sideeffects.handler(CHAT_ADD)
def _chat_add(db: Session, payload: dict) -> None:
    _chat_sync(db, CHAT_ADD, payload)


@sideeffects.handler(CHAT_REMOVE)
def _chat_remove(db: Session, payload: dict) -> None:
    _chat_sync(db, CHAT_REMOVE, payload)


def post_to_group(db: Session, group_id: str, content: str, topic: str = "general", as_bot: str | None = None) -> str | None:
    group = get_group(db, group_id)
    if not group.zulip_channel_id:
        return None
    return get_chat_bridge().send_channel_message(group.zulip_channel_id, topic, content, as_bot=as_bot)


def erase_user(db: Session, user_id: str) -> int:
    """Account deletion: leave every group (and its Zulip channel), drop the membership rows, and hand
    `created_by` of groups they created to the longest-standing remaining admin (or member). Returns groups touched."""
    from sqlalchemy import delete as sa_delete

    rows = db.execute(select(GroupMember).where(GroupMember.user_id == user_id)).scalars().all()
    for m in rows:
        if m.left_at is None:
            remove_member(db, m.group_id, user_id)
    db.execute(sa_delete(GroupMember).where(GroupMember.user_id == user_id))
    owned = db.execute(select(Group).where(Group.created_by == user_id)).scalars().all()
    for g in owned:
        heirs = db.execute(select(GroupMember).where(GroupMember.group_id == g.id, GroupMember.left_at.is_(None))
                           .order_by(GroupMember.role != "admin", GroupMember.joined_at)).scalars().all()
        g.created_by = heirs[0].user_id if heirs else ""
        if heirs and heirs[0].role != "admin":
            heirs[0].role = "admin"
    db.flush()
    return len(rows)
