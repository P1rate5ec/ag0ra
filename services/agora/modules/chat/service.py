"""The member's conversations (group channels + DMs) with last-message preview, unread count, membership state and an
exact deep link into the chat engine. Previews are read from the engine at request time, scoped to the member
(see bridge/zulip_conversations.py) and never stored; Agora keeps only read markers (message ids)."""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge
from agora.core.errors import Forbidden
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User

from . import links, status
from .models import ReadMarker

log = logging.getLogger("agora.chat")
PER_CONVERSATION = 50  # messages read per conversation; unread counts stop there ("50+")
MAX_GROUPS = 200
PREVIEW_CHARS = 120


# ---- previews
_CODE = re.compile(r"```.*?(```|$)", re.DOTALL)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MENTION = re.compile(r"@_?\*\*([^*|]+)(\|\d+)?\*\*")
_MARKS = re.compile(r"(\*\*|__|~~|`|^>+\s?|^#+\s)", re.MULTILINE)


def preview_text(content: str) -> str:
    """Plain one-line preview of a message's markdown source, at most 120 characters."""
    s = _CODE.sub(" [code] ", str(content or ""))
    s = _LINK.sub(r"\1", s)
    s = _MENTION.sub(r"@\1", s)
    s = _MARKS.sub("", s)
    s = re.sub(r"<[^>]+>", " ", s)  # rendered HTML from engines that ignore apply_markdown=false
    s = " ".join(s.split())
    return s if len(s) <= PREVIEW_CHARS else s[: PREVIEW_CHARS - 1].rstrip() + "…"


def _iso(ts: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), tz=UTC).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# ---- unread
def _unread(msgs: list[dict[str, Any]], marker: str | None, me: str) -> tuple[int, bool]:
    """(count, capped). Unread = after the read marker and after the member's own latest message, not by the member,
    and not flagged read by the engine (member-scoped reads only). `capped` = the window may hide more."""
    start = -1
    if marker is not None:
        ids = [str(m["id"]) for m in msgs]
        if marker in ids:
            start = ids.index(marker)
        elif marker.isdigit() and all(i.isdigit() for i in ids):
            start = max([k for k, i in enumerate(ids) if int(i) <= int(marker)], default=-1)
    mine = [k for k, m in enumerate(msgs) if str(m.get("sender_id")) == me]
    if mine:
        start = max(start, mine[-1])
    n = sum(1 for m in msgs[start + 1:] if str(m.get("sender_id")) != me and m.get("read") is not True)
    capped = n > 0 and len(msgs) >= PER_CONVERSATION and start < 0
    return n, capped


def markers_for(db: Session, user_id: str) -> dict[str, str]:
    return dict(db.execute(select(ReadMarker.conversation_id, ReadMarker.message_id)
                           .where(ReadMarker.user_id == user_id)).all())


# ---- membership
def groups_of(db: Session, user_id: str) -> list[Group]:
    q = (select(Group).join(GroupMember, GroupMember.group_id == Group.id)
         .where(GroupMember.user_id == user_id, GroupMember.left_at.is_(None), Group.status != "archived")
         .order_by(Group.name).limit(MAX_GROUPS))
    return list(db.scalars(q).all())


def _blocked(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation import api as moderation
    except ImportError:
        return set()
    return set(moderation.blocked_ids(db, user_id))


def _dm_members(conversation_id: str) -> list[str] | None:
    fn = getattr(get_chat_bridge(), "dm_members", None)
    if fn is not None:
        return fn(conversation_id)
    if conversation_id.startswith("dm:"):
        return [x for x in conversation_id[3:].split(",") if x]
    return None


def is_participant(db: Session, user: User, conversation_id: str) -> bool:
    """A group channel of an active membership, or a DM that includes the member's chat account."""
    members = _dm_members(conversation_id)
    if members is not None:
        return bool(user.zulip_user_id) and str(user.zulip_user_id) in members
    return any(g.zulip_channel_id == conversation_id for g in groups_of(db, user.id))


# ---- listing
def _users_by_zulip(db: Session, zids: set[str]) -> dict[str, User]:
    if not zids:
        return {}
    return {str(u.zulip_user_id): u for u in db.scalars(select(User).where(User.zulip_user_id.in_(sorted(zids))))}


def _last(msgs: list[dict[str, Any]], me: str, users: dict[str, User], blocked: set[str]) -> dict[str, Any] | None:
    if not msgs:
        return None
    m = msgs[-1]
    sender = users.get(str(m.get("sender_id")))
    hidden = bool(sender and sender.id in blocked)
    return {"id": str(m["id"]), "at": _iso(m.get("timestamp")), "topic": m.get("topic"),
            "sender_name": "" if hidden else (sender.display_name if sender else str(m.get("sender_name") or "")),
            "sender_is_me": str(m.get("sender_id")) == me,
            "preview": None if hidden else preview_text(m.get("content", "")), "hidden": "blocked" if hidden else None}


def list_conversations(db: Session, user_id: str, only: str | None = None) -> dict[str, Any]:
    """Everything the Chats screen needs. `only` = one conversation id (deep-link landing)."""
    user = db.get(User, user_id)
    if user is None:
        raise Forbidden("unknown member")
    account = status.account_status(db, user_id)
    groups = groups_of(db, user_id)
    by_channel = {g.zulip_channel_id: g for g in groups if g.zulip_channel_id}
    states = status.channel_states(db, user, list(by_channel))
    me = str(user.zulip_user_id or "")
    chat = get_chat_bridge()
    engine, scope, convs = "ok", None, {}
    fetch = getattr(chat, "recent_conversations", None)
    if not me:
        engine = "no_account"
    elif fetch is None:
        engine = "unsupported"
    else:
        ready = [c for c, s in states.items() if s == "ready" and (only is None or c == only)]
        try:
            res = fetch(me, ready, per_conversation=PER_CONVERSATION)
            scope = res.get("scope")
            convs = {c["conversation_id"]: c for c in res.get("conversations", [])}
        except Exception as exc:  # noqa: BLE001 - shown as "unreachable", the list still renders from Agora's data
            log.warning("chat overview unavailable (%s)", type(exc).__name__)
            engine = "unreachable"
    blocked = _blocked(db, user_id)
    markers = markers_for(db, user_id)
    zids = {str(s.get("sender_id")) for c in convs.values() for s in c.get("messages", [])}
    zids |= {str(z) for c in convs.values() for z in c.get("member_ids", [])}
    users = _users_by_zulip(db, zids)
    items: list[dict[str, Any]] = []
    for cid, g in by_channel.items():
        if only is not None and cid != only:
            continue
        c = convs.get(cid, {})
        msgs = c.get("messages", [])
        n, capped = _unread(msgs, markers.get(cid), me)
        last = _last(msgs, me, users, blocked)
        items.append({"conversation_id": cid, "kind": "group", "title": g.name, "group_id": g.id, "user_ids": [],
                      "membership": {"ready": "member"}.get(states[cid], states[cid]),
                      "available": bool(c) and not c.get("error"), "last_message": last, "unread": n,
                      "unread_capped": capped,
                      "narrow": links.channel_narrow(cid, c.get("name")),
                      "latest_narrow": links.channel_narrow(cid, c.get("name"), last["topic"], last["id"]) if last and last["topic"] else None})
    for cid, c in convs.items():
        if c.get("kind") != "dm" or (only is not None and cid != only):
            continue
        members = [str(z) for z in c.get("member_ids", [])]
        humans = [users[z] for z in members if z != me and z in users and not users[z].is_agent]
        if any(u.id in blocked for u in humans):
            continue  # a DM with someone blocked either way is not listed
        msgs = c.get("messages", [])
        names = [u.display_name for u in humans] or sorted({str(m.get("sender_name") or "") for m in msgs
                                                              if str(m.get("sender_id")) != me} - {""})
        n, capped = _unread(msgs, markers.get(cid), me)
        last = _last(msgs, me, users, blocked)
        items.append({"conversation_id": cid, "kind": "dm", "title": ", ".join(names) or "Agora", "group_id": None,
                      "user_ids": [u.id for u in humans], "membership": "member", "available": True,
                      "last_message": last, "unread": n, "unread_capped": capped,
                      "narrow": links.dm_narrow(members, me),
                      "latest_narrow": links.dm_narrow(members, me, last["id"]) if last else None})
    for it in items:
        it["url"] = links.absolute(it["narrow"])
        it["latest_url"] = links.absolute(it["latest_narrow"]) if it["latest_narrow"] else None
    items.sort(key=lambda i: (i["last_message"] is None, -(_ts(i["last_message"])), i["title"].lower()))
    return {"account": account, "engine": engine, "unread_source": "engine+agora" if scope == "member" else "agora",
            "chat_url": links.public_base() or None, "conversations": items,
            "total_unread": sum(i["unread"] for i in items)}


def _ts(last: dict[str, Any] | None) -> float:
    if not last or not last.get("at"):
        return 0.0
    return datetime.fromisoformat(last["at"]).timestamp()


# ---- read markers
def _later(new: str, old: str | None) -> bool:
    if old is None or not (new.isdigit() and old.isdigit()):
        return True
    return int(new) >= int(old)


def _marker_q(db: Session, user_id: str, conversation_id: str) -> Any:
    q = select(ReadMarker).where(ReadMarker.user_id == user_id, ReadMarker.conversation_id == conversation_id)
    return q.with_for_update() if db.get_bind().dialect.name == "postgresql" else q


def set_marker(db: Session, user_id: str, conversation_id: str, message_id: str) -> ReadMarker:
    """Upsert the member's marker; numeric engine ids never move backwards (a stale tab cannot un-read). The row is
    locked on Postgres, so parallel requests serialize and the highest id wins."""
    row = db.scalar(_marker_q(db, user_id, conversation_id))
    if row is None:
        row = ReadMarker(user_id=user_id, conversation_id=conversation_id, message_id=message_id)
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            return row
        except IntegrityError:  # a parallel request created it a moment ago
            row = db.scalar(_marker_q(db, user_id, conversation_id).execution_options(populate_existing=True))
            if row is None:
                raise
    if _later(message_id, row.message_id):
        row.message_id, row.updated_at = message_id, utcnow()
        db.flush()
    return row


def mark_read(db: Session, user_id: str, conversation_id: str, message_id: str) -> dict[str, Any]:
    user = db.get(User, user_id)
    if user is None or not is_participant(db, user, conversation_id):
        raise Forbidden("not a conversation you are in")
    row = set_marker(db, user_id, conversation_id, message_id)
    return {"conversation_id": conversation_id, "message_id": row.message_id}


def mark_all_read(db: Session, user_id: str) -> dict[str, Any]:
    out = list_conversations(db, user_id)
    n = 0
    for it in out["conversations"]:
        if it["last_message"] and it["unread"]:
            set_marker(db, user_id, it["conversation_id"], it["last_message"]["id"])
            n += 1
    return {"marked": n}
