"""Paper room creation and views."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .generate import AI_LABEL, generate_summary
from .identifiers import PaperId, parse_identifier
from .links import extract_links
from .models import PaperRoom
from .resolver import resolve_metadata

CREATE_LIMIT_PER_HOUR = 20
REGEN_COOLDOWN = timedelta(minutes=5)


class TooMany(Exception):
    pass


def _connections(db: Session, user_id: str) -> list[str]:
    try:
        from agora.modules.requests.api import connections_of

        return list(connections_of(db, user_id))
    except Exception:  # noqa: BLE001
        return []


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import is_blocked

        return bool(is_blocked(db, a, b))
    except Exception:  # noqa: BLE001
        return False


def _may_join(db: Session, group_id: str, user_id: str) -> bool:
    """Joining a room shares a channel with everyone in it, so the joiner must be able to reach each human member
    (no block either way, the rule for younger members; moderation.api.may_reach), and an admin's removal stands
    (third-pass audit N2, N14). Fails closed when either module is missing."""
    try:
        from agora.modules.groups import api as gapi
        from agora.modules.moderation import api as mod
    except ImportError:
        return False
    if gapi.is_removed(db, group_id, user_id):
        return False
    humans = groups.member_ids(db, group_id, humans_only=True)
    return all(mod.may_reach(db, user_id, m) for m in humans if m != user_id)


def _find_existing(db: Session, ids: list[tuple[str, str]], user_id: str, audience: str) -> PaperRoom | None:
    conds = []
    for col, val in ids:
        conds.append(getattr(PaperRoom, col) == val)
    rooms = db.execute(select(PaperRoom).where(or_(*conds)).order_by(PaperRoom.created_at)).scalars().all()
    conns = set(_connections(db, user_id)) if audience == "network" else set()
    for r in rooms:
        if groups.is_member(db, r.group_id, user_id):
            return r
        if (audience == "network" and r.created_by in conns and not _blocked(db, user_id, r.created_by)
                and _may_join(db, r.group_id, user_id)):
            groups.add_member(db, r.group_id, user_id)
            return r
    return None


def room_for_paper_obj(db: Session, identifier: str, creator_id: str, audience: str = "mine") -> tuple[PaperRoom, bool]:
    """Returns (room, created). Reuses a room for the same paper within the audience."""
    if audience not in ("mine", "network"):
        raise BadRequest("audience must be 'mine' or 'network'")
    pid: PaperId = parse_identifier(identifier)
    ids = [("arxiv_id", pid.arxiv_id)] if pid.arxiv_id else [("doi", pid.doi or "")]
    existing = _find_existing(db, ids, creator_id, audience)
    if existing:
        return existing, False
    recent = db.execute(select(func.count()).select_from(PaperRoom).where(
        PaperRoom.created_by == creator_id, PaperRoom.created_at > utcnow() - timedelta(hours=1))).scalar_one()
    if recent >= CREATE_LIMIT_PER_HOUR:
        raise TooMany("too many paper rooms created recently")
    meta = resolve_metadata(db, pid)
    ids2 = [(c, meta[c]) for c in ("doi", "arxiv_id") if meta.get(c)]
    existing = _find_existing(db, ids2, creator_id, audience) if ids2 else None
    if existing:
        return existing, False
    title = meta["title"]
    group = groups.create_group(db, f"Paper: {title[:150]}", creator_id, description=meta["url"][:500],
                                kind="paper_room", meta={"paper_key": pid.key})
    links = extract_links(meta["abstract"], *meta["links"], meta["url"])
    summary, questions = generate_summary(title, meta["abstract"], db, creator_id)
    room = PaperRoom(group_id=group.id, created_by=creator_id, key=pid.key, doi=meta["doi"], arxiv_id=meta["arxiv_id"],
                     title=title, abstract=meta["abstract"], authors=meta["authors"], year=meta["year"] if isinstance(
                         meta["year"], int) else None, url=meta["url"], references=meta["references"],
                     summary=summary, questions=questions, links=links, last_regen_at=utcnow())
    db.add(room)
    db.flush()
    _post_autopilot(db, room)
    return room, True


def _post_autopilot(db: Session, room: PaperRoom) -> None:
    lines = [f"**{room.title}**", room.url, "", f"*{AI_LABEL}*", "", "**Summary**", room.summary, "", "**Key questions**"]
    lines += [f"{i}. {q}" for i, q in enumerate(room.questions, 1)]
    if room.links:
        lines += ["", "**Linked code and data**"] + [f"- {x['kind']}: {x['url']}" for x in room.links]
    groups.post_to_group(db, room.group_id, "\n".join(lines), topic="Paper")


def network_citers(db: Session, room: PaperRoom, viewer_id: str) -> list[dict[str, Any]]:
    """Who in the viewer's own network cited or wrote this paper. Computed per viewer, never posted to the room."""
    if not room.doi:
        return []
    try:
        from agora.modules.integrations.api import cited_by_users

        raw = cited_by_users(db, room.doi) or []
    except Exception:  # noqa: BLE001
        return []
    conns = set(_connections(db, viewer_id))
    out: list[dict[str, Any]] = []
    for item in raw:
        uid = item.get("user_id") if isinstance(item, dict) else item
        if not isinstance(uid, str) or uid not in conns or uid == viewer_id or _blocked(db, viewer_id, uid):
            continue
        u = db.get(User, uid)
        out.append({"user_id": uid, "display_name": u.display_name if u else "",
                    "relation": (item.get("relation") if isinstance(item, dict) else None) or "cited"})
    return out


def get_room_for_member(db: Session, room_id: str, user_id: str) -> PaperRoom:
    room = db.get(PaperRoom, room_id)
    if room is None or not groups.is_member(db, room.group_id, user_id):
        raise NotFound("paper room not found")  # same answer for non-members: no existence leak
    return room


def room_view(db: Session, room: PaperRoom, viewer_id: str) -> dict[str, Any]:
    members = []
    for uid in groups.member_ids(db, room.group_id):
        u = db.get(User, uid)
        members.append({"user_id": uid, "display_name": u.display_name if u else "", "is_agent": bool(u and u.is_agent)})
    return {
        "id": room.id, "group_id": room.group_id,
        "paper": {"title": room.title, "abstract": room.abstract, "authors": room.authors, "year": room.year,
                  "doi": room.doi, "arxiv_id": room.arxiv_id, "url": room.url},
        "summary": room.summary, "summary_is_ai": True, "questions": room.questions, "links": room.links,
        "network_citers": network_citers(db, room, viewer_id), "members": members,
    }


def list_rooms(db: Session, user_id: str) -> list[dict[str, Any]]:
    gids = [g.id for g in groups.groups_of(db, user_id) if g.kind == "paper_room"]
    if not gids:
        return []
    rooms = db.execute(select(PaperRoom).where(PaperRoom.group_id.in_(gids)).order_by(PaperRoom.created_at.desc())).scalars().all()
    return [{"id": r.id, "group_id": r.group_id, "title": r.title, "doi": r.doi, "arxiv_id": r.arxiv_id, "year": r.year}
            for r in rooms]


def join_room(db: Session, room_id: str, user_id: str) -> PaperRoom:
    room = db.get(PaperRoom, room_id)
    if room is None:
        raise NotFound("paper room not found")
    if groups.is_member(db, room.group_id, user_id):
        return room
    allowed = (room.created_by in _connections(db, user_id) and not _blocked(db, user_id, room.created_by)
               and _may_join(db, room.group_id, user_id))
    if not allowed:
        raise NotFound("paper room not found")
    groups.add_member(db, room.group_id, user_id)
    return room


def leave_room(db: Session, room_id: str, user_id: str) -> None:
    room = get_room_for_member(db, room_id, user_id)
    groups.remove_member(db, room.group_id, user_id)


def regenerate(db: Session, room_id: str, user_id: str) -> PaperRoom:
    room = get_room_for_member(db, room_id, user_id)
    now = utcnow()
    last = room.last_regen_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=now.tzinfo)
    if last is not None and now - last < REGEN_COOLDOWN:
        raise TooMany("summary was regenerated recently; try again in a few minutes")
    room.summary, room.questions = generate_summary(room.title, room.abstract, db, user_id)
    room.last_regen_at = now
    db.flush()
    groups.post_to_group(db, room.group_id, f"*{AI_LABEL}* regenerated the summary:\n\n{room.summary}", topic="Paper")
    return room


__all__ = ["Forbidden", "TooMany"]
