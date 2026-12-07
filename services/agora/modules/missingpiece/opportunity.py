"""Opportunity team-builder: grant calls, conferences, postdocs and jobs matched to profiles."""
from __future__ import annotations

from datetime import date
from itertools import combinations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.db import cosine
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.models import User
from agora.core.notify import notify

from . import service as mp
from .models import Opportunity, TeamInvite

KINDS = {"grant", "conference", "postdoc", "job"}
MAX_TEAM = 8


def opp_text(o: Opportunity) -> str:
    return " ".join([o.title, o.description, " ".join(o.fields or [])])


def view(o: Opportunity) -> dict:
    return {"id": o.id, "poster_id": o.poster_id, "kind": o.kind, "title": o.title, "description": o.description,
            "fields": o.fields, "deadline": o.deadline.isoformat() if o.deadline else None, "url": o.url,
            "status": o.status}


def create(db: Session, poster_id: str, kind: str, title: str, description: str = "", fields: list[str] | None = None,
           deadline: date | None = None, url: str = "") -> Opportunity:
    if kind not in KINDS:
        raise BadRequest("kind must be one of " + ", ".join(sorted(KINDS)))
    if not title.strip():
        raise BadRequest("title required")
    if url and not url.startswith(("https://", "http://")):
        raise BadRequest("url must be http(s)")
    mp.check_text(title, description)
    o = Opportunity(poster_id=poster_id, kind=kind, title=title.strip(), description=description,
                    fields=list(fields or [])[:20], deadline=deadline, url=url)
    db.add(o)
    db.flush()
    return o


def get(db: Session, opp_id: str) -> Opportunity:
    o = db.get(Opportunity, opp_id)
    if o is None:
        raise NotFound("opportunity not found")
    return o


def list_open(db: Session, today: date | None = None) -> list[dict]:
    today = today or date.today()
    rows = db.execute(select(Opportunity).where(Opportunity.status == "open")
                      .order_by(Opportunity.created_at.desc())).scalars().all()
    return [view(o) for o in rows if o.deadline is None or o.deadline >= today]


def matches(db: Session, opp_id: str, viewer_id: str, limit: int = 20) -> list[dict]:
    """People matched to the opportunity (never the viewer, never anyone blocked either way)."""
    o = get(db, opp_id)
    exclude = {viewer_id, o.poster_id} | mp.blocked_ids(db, viewer_id)
    out = []
    for hit in mp.search_people(db, opp_text(o), exclude, limit * 2):
        uid = hit["user_id"]
        if uid in exclude or not mp._eligible(db, uid) or mp.is_blocked(db, viewer_id, uid):
            continue
        out.append({"user_id": uid, "score": hit.get("score", 0.0), "why": hit.get("why", "")})
    return out[:limit]


def for_user(db: Session, user_id: str, limit: int = 20, today: date | None = None) -> list[dict]:
    """Open opportunities ranked by similarity to the user's profile text."""
    try:
        from agora.modules.profile import api as p
        ptxt = p.profile_text(db, user_id) or ""
    except ImportError:
        ptxt = ""
    blocked = mp.blocked_ids(db, user_id)
    pv = embed_one(ptxt) if ptxt.strip() else None
    scored = []
    for item in list_open(db, today):
        if item["poster_id"] in blocked:
            continue
        o = db.get(Opportunity, item["id"])
        score = cosine(pv, embed_one(opp_text(o))) if pv else 0.0
        scored.append({**item, "score": round(score, 4)})
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:limit]


def form_team(db: Session, opp_id: str, creator_id: str, user_ids: list[str], name: str = "") -> dict:
    """Create a group with the creator and invite selected matches; each is added only when they accept."""
    o = get(db, opp_id)
    if o.status != "open":
        raise Conflict("opportunity closed")
    selected = [u for u in dict.fromkeys(user_ids) if u != creator_id]
    if not selected or len(selected) > MAX_TEAM:
        raise BadRequest(f"select 1 to {MAX_TEAM} people")
    allowed = {m["user_id"] for m in matches(db, opp_id, creator_id, limit=100)}
    if set(selected) - allowed:
        raise BadRequest("only matched, compatible people can be invited")
    for a, b in combinations(selected, 2):
        if mp.is_blocked(db, a, b):
            raise BadRequest("selection includes people who cannot work together")
    group = groups.create_group(db, name or f"Team: {o.title}"[:200], creator_id, [], description=o.description[:1000],
                                kind="team", meta={"opportunity_id": o.id})
    invites = []
    for uid in selected:
        inv = TeamInvite(opportunity_id=o.id, group_id=group.id, inviter_id=creator_id, user_id=uid)
        db.add(inv)
        db.flush()
        invites.append(inv.id)
        notify(db, uid, "missingpiece.team_invite", "You were invited to form a team", o.title,
               {"invite_id": inv.id, "opportunity_id": o.id, "group_id": group.id})
    return {"group_id": group.id, "invite_ids": invites}


def answer_invite(db: Session, invite_id: str, user_id: str, accept: bool) -> dict:
    inv = db.get(TeamInvite, invite_id)
    if inv is None or inv.user_id != user_id:
        raise NotFound("invite not found")
    if inv.status != "invited":
        raise Conflict("already answered")
    if accept and mp.is_blocked(db, inv.inviter_id, user_id):
        raise NotFound("invite not found")
    inv.status = "accepted" if accept else "declined"
    if accept:
        groups.add_member(db, inv.group_id, user_id)
    return {"status": inv.status, "group_id": inv.group_id if accept else None}


def my_invites(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(TeamInvite).where(TeamInvite.user_id == user_id, TeamInvite.status == "invited")).scalars().all()
    out = []
    for r in rows:
        o = db.get(Opportunity, r.opportunity_id)
        inviter = db.get(User, r.inviter_id)
        out.append({"invite_id": r.id, "opportunity_id": r.opportunity_id, "opportunity_title": o.title if o else "",
                    "group_id": r.group_id, "inviter_id": r.inviter_id, "inviter_name": inviter.display_name if inviter else "",
                    "status": r.status})
    return out
