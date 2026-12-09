"""Signed, expiring, revocable invite links (Kimi M10, plan Phase 2 item 5).

URL: `/join/<token>`, token = `<link id>.<signature>`, signature = HMAC-SHA256 over (link id, group id, expiry) with
a key derived from the server secret, cut to 24 bytes, base64url. The signature is not stored: a leaked copy of the
table cannot forge a link, and changing the server secret voids every link at once (kill switch).

Redeeming a link makes the holder a member at once (a group admin made the link). Single use is enforced by a
conditional UPDATE (`uses < max_uses`) under the group row lock, so racing redeemers can never exceed `max_uses`.
A 13 to 17 member may redeem a link: joining is their own choice. Every join records provenance `invite` with the
link creator as inviter and the link id, `chosen` True and not `vetted` (states.py). For the rule for younger members
(moderation/teen.py) such a join is the younger member's choice but counts only once that rule's other conditions hold,
and an adult who came in through a younger member's link is never "let in" by them. People an admin removed (or
banned) cannot use a link: a removal is lifted only by an admin's direct invite or approval (third-pass N14).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agora.core import events
from agora.core import groups as core
from agora.core.config import get_settings
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group, User
from agora.core.notify import notify

from . import states
from .models import GroupInviteLink

MIN_HOURS, MAX_HOURS, DEFAULT_HOURS = 1, 30 * 24, 7 * 24
MAX_USES_LIMIT = 50
MAX_ACTIVE_LINKS = 20
_DOMAIN = b"agora-group-invite-link:v1"
NOT_USABLE = "this invite link cannot be used"


def _key() -> bytes:
    s = get_settings()
    return hashlib.sha256(_DOMAIN + b":" + (s.secrets_key or s.internal_webhook_secret).encode()).digest()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def _sig(link_id: str, group_id: str, expires_at: datetime) -> str:
    msg = f"{link_id}|{group_id}|{int(_aware(expires_at).timestamp())}".encode()
    return base64.urlsafe_b64encode(hmac.new(_key(), msg, hashlib.sha256).digest()[:24]).rstrip(b"=").decode()


def token_for(link: GroupInviteLink) -> str:
    return f"{link.id}.{_sig(link.id, link.group_id, link.expires_at)}"


def _from_token(db: Session, token: str) -> GroupInviteLink:
    """The link a token names, or 404 for anything forged, malformed or unknown (one answer for all)."""
    link_id, _, sig = (token or "").partition(".")
    if not link_id or not sig or len(token) > 200:
        raise NotFound("invite link not found")
    link = db.get(GroupInviteLink, link_id)
    if link is None or not hmac.compare_digest(sig, _sig(link.id, link.group_id, link.expires_at)):
        raise NotFound("invite link not found")
    return link


def link_status(link: GroupInviteLink, now: datetime | None = None) -> str:
    """active | revoked | expired | used_up"""
    if link.revoked_at is not None:
        return "revoked"
    if _aware(link.expires_at) <= (now or utcnow()):
        return "expired"
    return "used_up" if link.uses >= link.max_uses else "active"


def describe_link(link: GroupInviteLink) -> dict[str, Any]:
    return {"id": link.id, "token": token_for(link), "path": f"/join/{token_for(link)}",
            "expires_at": _aware(link.expires_at).isoformat(), "max_uses": link.max_uses, "uses": link.uses,
            "status": link_status(link), "created_by": link.created_by,
            "created_at": _aware(link.created_at).isoformat() if link.created_at else None}


def create_link(db: Session, group: Group, admin_id: str, max_uses: int = 1,
                expires_in_hours: int = DEFAULT_HOURS) -> GroupInviteLink:
    if group.status == "archived":
        raise Conflict("group is archived")
    if group.kind == "interview":
        raise BadRequest("interview rooms cannot have invite links")
    if not 1 <= max_uses <= MAX_USES_LIMIT:
        raise BadRequest(f"max_uses must be between 1 and {MAX_USES_LIMIT}")
    if not MIN_HOURS <= expires_in_hours <= MAX_HOURS:
        raise BadRequest(f"expires_in_hours must be between {MIN_HOURS} and {MAX_HOURS}")
    active = [lk for lk in list_links(db, group.id) if lk.revoked_at is None and link_status(lk) == "active"]
    if len(active) >= MAX_ACTIVE_LINKS:
        raise Conflict(f"at most {MAX_ACTIVE_LINKS} active invite links per group: revoke one first")
    # whole seconds, so the signed expiry is the same after a database round trip
    expires = (utcnow() + timedelta(hours=expires_in_hours)).replace(microsecond=0)
    link = GroupInviteLink(group_id=group.id, created_by=admin_id, expires_at=expires, max_uses=max_uses, uses=0)
    db.add(link)
    db.flush()
    events.publish(db, "group.invite_link_created", {"group_id": group.id, "link_id": link.id})
    return link


def list_links(db: Session, group_id: str) -> list[GroupInviteLink]:
    return list(db.execute(select(GroupInviteLink).where(GroupInviteLink.group_id == group_id)
                           .order_by(GroupInviteLink.created_at.desc())).scalars())


def revoke_link(db: Session, group_id: str, link_id: str, admin_id: str) -> GroupInviteLink:
    link = db.get(GroupInviteLink, link_id)
    if link is None or link.group_id != group_id:
        raise NotFound("invite link not found")
    if link.revoked_at is None:
        link.revoked_at, link.revoked_by = utcnow(), admin_id
        db.flush()
    return link


def _public(group: Group) -> bool:
    from .discovery import is_public

    return is_public(group)


def preview(db: Session, token: str, viewer_id: str) -> dict[str, Any]:
    """What a link holder may see before joining: name, member count, and the description only for public groups
    (a private group's description can hold unpublished research; the link may have been forwarded). Never member
    names, admins or the chat channel. A link that no longer works says why, without any group details."""
    link = _from_token(db, token)
    group = db.get(Group, link.group_id)
    status = link_status(link)
    if group is None or group.status == "archived":
        status = "revoked"
    out: dict[str, Any] = {"status": status, "expires_at": _aware(link.expires_at).isoformat(), "group": None,
                           "my_state": None}
    if status != "active" or group is None:
        return out
    my_state = states.state_of(db, group.id, viewer_id)
    out["my_state"] = my_state
    if my_state in ("banned", "removed"):  # accept would refuse them: say so before they try
        out["status"] = "not_allowed"
        return out
    out["group"] = {"id": group.id if my_state == "member" else None, "name": group.name,
                    "description": group.description if _public(group) or my_state == "member" else "",
                    "member_count": len(core.member_ids(db, group.id)), "visibility": "public" if _public(group) else "private"}
    return out


def accept(db: Session, token: str, user_id: str) -> dict[str, Any]:
    """Redeem a link: the holder becomes a member. Order matters: lock the group, run every check, then take one use
    with a conditional UPDATE, then add the member. Any failure rolls the use back with the transaction."""
    from .service import _check_capacity, _lock_group

    link = _from_token(db, token)
    group = db.get(Group, link.group_id)
    if group is None or group.status == "archived":
        raise Conflict("this invite link no longer works")
    user = db.get(User, user_id)
    if user is None or user.status != "active":
        raise NotFound("user not found")
    if user.is_agent:
        raise Forbidden("AI agents cannot use invite links; a human must invite them")
    _lock_group(db, group.id)
    status = link_status(link)
    if status != "active":
        raise Conflict(f"this invite link is {status.replace('_', ' ')}")
    if core.is_member(db, group.id, user_id):
        raise Conflict("already a member")
    if (states.was_removed(db, group.id, user_id)  # removed or banned: only an admin's own step re-admits (N14)
            or states.blocked_with_a_member(db, group.id, user_id)):
        raise Forbidden(NOT_USABLE)  # same answer for a ban, a removal and a block: never reveal which member
    _check_capacity(db, group)
    took = db.execute(update(GroupInviteLink).where(
        GroupInviteLink.id == link.id, GroupInviteLink.revoked_at.is_(None),
        GroupInviteLink.uses < GroupInviteLink.max_uses, GroupInviteLink.expires_at > utcnow(),
    ).values(uses=GroupInviteLink.uses + 1).execution_options(synchronize_session=False)).rowcount
    if took != 1:
        raise Conflict("this invite link is used up")
    core.add_member(db, group.id, user_id)
    states.record_join(db, group.id, user_id, "invite", by_user_id=link.created_by, link_id=link.id)
    db.refresh(link)
    events.publish(db, "group.joined_via_link", {"group_id": group.id, "user_id": user_id, "link_id": link.id,
                                                  "invited_by": link.created_by})
    if core.is_member(db, group.id, link.created_by):
        notify(db, link.created_by, "group_link_joined", f"Someone joined {group.name} with your invite link", "",
               {"group_id": group.id})
    return {"status": "member", "group_id": group.id}
