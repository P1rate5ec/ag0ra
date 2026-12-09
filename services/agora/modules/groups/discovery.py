"""Privacy-appropriate group discovery (plan Phase 2 item 6).

A group is private unless an admin makes it public (`Group.meta["visibility"] = "public"`). Public groups are listed
in the directory and the search; anyone may ask to join them and an admin approves. Private groups are never listed:
people get in through a direct invite or an invite link. Older rows that set `meta.discoverable` or `meta.listed`
count as public (the search used those flags before this module existed).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.errors import BadRequest, NotFound
from agora.core.models import Group

from . import states

VISIBILITIES = ("private", "public")
# Kinds that can never be listed: interview rooms are one-to-one by design; post discussions join by themselves.
UNLISTABLE_KINDS = ("interview", "discuss")
CANDIDATES = 200


def is_public(group: Group) -> bool:
    meta = group.meta or {}
    if meta.get("visibility") in VISIBILITIES:
        return meta["visibility"] == "public"
    return meta.get("discoverable") is True or meta.get("listed") is True


def visibility_of(group: Group) -> str:
    return "public" if is_public(group) else "private"


def set_visibility(group: Group, visibility: str) -> None:
    if visibility not in VISIBILITIES:
        raise BadRequest("visibility must be private or public")
    if visibility == "public" and group.kind in UNLISTABLE_KINDS:
        raise BadRequest("this kind of group cannot be public")
    meta = {k: v for k, v in (group.meta or {}).items() if k not in ("discoverable", "listed")}
    group.meta = {**meta, "visibility": visibility}


def _blocked(db: Session, viewer_id: str) -> set[str]:
    """Blocks both ways. Fails closed: when blocks cannot be read, discovery refuses rather than show blocked people's
    groups (same 503 as the rest of the groups module)."""
    from .service import _moderation_unavailable

    try:
        from agora.modules.moderation.api import blocked_ids
    except ImportError as exc:
        raise _moderation_unavailable() from exc
    try:
        return set(blocked_ids(db, viewer_id))
    except Exception as exc:
        raise _moderation_unavailable() from exc


def listable(group: Group, hidden_creators: set[str]) -> bool:
    return (is_public(group) and group.status == "open" and group.kind not in UNLISTABLE_KINDS
            and group.created_by not in hidden_creators)


def card(db: Session, group: Group, viewer_id: str) -> dict[str, Any]:
    """Directory/preview card: name, description, size and the viewer's own state. Never members or the channel."""
    return {"id": group.id, "name": group.name, "description": group.description, "kind": group.kind,
            "member_count": len(core.member_ids(db, group.id)), "visibility": visibility_of(group),
            "my_state": states.state_of(db, group.id, viewer_id)}


def explore(db: Session, viewer_id: str, q: str = "", limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """Public groups, newest first, optionally filtered by `q` in name or description."""
    hidden = _blocked(db, viewer_id)
    stmt = select(Group).where(Group.status == "open", Group.kind.notin_(UNLISTABLE_KINDS))
    q = " ".join((q or "").split())[:200]
    if q:
        pat = "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(func.lower(Group.name).like(pat, escape="\\"),
                              func.lower(Group.description).like(pat, escape="\\")))
    rows = db.execute(stmt.order_by(Group.created_at.desc()).limit(CANDIDATES)).scalars().all()
    public = [g for g in rows if listable(g, hidden)]
    page = public[offset:offset + limit]
    return {"groups": [card(db, g, viewer_id) for g in page], "total": len(public), "query": q}


def group_preview(db: Session, group_id: str, viewer_id: str) -> dict[str, Any]:
    """A group's card for someone who opened `/join/<group id>` or a search hit. Shown when the group is listed
    publicly, or when the viewer already has a state with it (member, invited, pending, removed, banned); otherwise
    404, the same answer as a group that does not exist."""
    group = db.get(Group, group_id)
    if group is None or group.status == "archived":
        raise NotFound("group not found")
    state = states.state_of(db, group.id, viewer_id)
    if state == "none" and not listable(group, _blocked(db, viewer_id)):
        raise NotFound("group not found")
    out = card(db, group, viewer_id)
    if not is_public(group) and state not in ("member",):
        out["description"] = ""  # private: only members read the description
    return out
