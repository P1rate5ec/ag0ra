"""Missing Piece: reverse matching. A blocker is posted; only matched people are pinged."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.db import cosine
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import MPPing, MPRequest, MPSettings

DEFAULT_BATCH = 5
WEEKLY_PING_CAP = 3  # max Missing Piece pings per person per rolling 7 days
WIDEN_AFTER_HOURS = 72
MAX_WAVES = 4
OFFERS = {"coauthorship", "paid", "acknowledgement", "skill_swap"}
VISIBILITIES = {"targeted", "board"}


def aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


# ---- lazy cross-module helpers -------------------------------------------------------------

def check_text(*texts: str) -> None:
    try:
        from agora.modules.moderation import api as mod
    except ImportError:
        return
    for t in texts:
        if not t:
            continue
        allowed, reasons = mod.check_text(t)
        if not allowed:
            raise BadRequest("text not allowed: " + ", ".join(reasons))


def blocked_ids(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation import api as mod
        return set(mod.blocked_ids(db, user_id))
    except ImportError:
        return set()


def is_blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod
        return bool(mod.is_blocked(db, a, b))
    except ImportError:
        return False


def search_people(db: Session, text: str, exclude: set[str], limit: int) -> list[dict[str, Any]]:
    """matching.api.search_people if present, else our own embedding search over profile text."""
    try:
        from agora.modules.matching import api as m
        return list(m.search_people(db, text, exclude_user_ids=tuple(exclude), limit=limit))
    except ImportError:
        pass
    try:
        from agora.modules.profile import api as p
    except ImportError:
        return []
    qv = embed_one(text)
    users = db.execute(select(User.id).where(User.status == "active", User.is_agent.is_(False))).scalars().all()
    scored = []
    for uid in users:
        if uid in exclude:
            continue
        ptxt = p.profile_text(db, uid) or ""
        if not ptxt.strip():
            continue
        s = cosine(qv, embed_one(ptxt))
        if s > 0:
            scored.append({"user_id": uid, "score": s, "why": "Profile overlaps with what this request needs."})
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:limit]


# ---- settings ------------------------------------------------------------------------------

def pings_enabled(db: Session, user_id: str) -> bool:
    row = db.execute(select(MPSettings).where(MPSettings.user_id == user_id)).scalar_one_or_none()
    return True if row is None else row.pings_enabled


def set_pings_enabled(db: Session, user_id: str, enabled: bool) -> dict:
    row = db.execute(select(MPSettings).where(MPSettings.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = MPSettings(user_id=user_id, pings_enabled=enabled)
        db.add(row)
    row.pings_enabled = enabled
    db.flush()
    return {"pings_enabled": enabled}


def pings_this_week(db: Session, user_id: str, now: datetime | None = None) -> int:
    since = (now or utcnow()) - timedelta(days=7)
    return db.execute(select(func.count()).select_from(MPPing).where(
        MPPing.user_id == user_id, MPPing.created_at >= since)).scalar_one()


def _eligible(db: Session, uid: str) -> bool:
    u = db.get(User, uid)
    return bool(u and u.status == "active" and not u.is_agent and pings_enabled(db, uid))


# ---- requests ------------------------------------------------------------------------------

def request_text(req: MPRequest) -> str:
    return " ".join([req.title, req.description, " ".join(req.skills or []), req.field])


def create_request(db: Session, author_id: str, title: str, description: str = "", skills: list[str] | None = None,
                   field: str = "", offers: list[str] | None = None, visibility: str = "targeted",
                   group_id: str | None = None, batch_size: int = DEFAULT_BATCH) -> MPRequest:
    title = title.strip()
    if not title:
        raise BadRequest("title required")
    if visibility not in VISIBILITIES:
        raise BadRequest("visibility must be targeted or board")
    offers = list(dict.fromkeys(offers or []))
    if set(offers) - OFFERS:
        raise BadRequest("unknown offer; allowed: " + ", ".join(sorted(OFFERS)))
    skills = [s.strip() for s in (skills or []) if s.strip()][:20]
    if group_id:
        groups.require_member(db, group_id, author_id)
    check_text(title, description, field, " ".join(skills))
    req = MPRequest(author_id=author_id, group_id=group_id, title=title, description=description, skills=skills,
                    field=field, offers=offers, visibility=visibility, batch_size=max(1, min(batch_size, 20)))
    db.add(req)
    db.flush()
    ping_next(db, req)
    return req


def get_request(db: Session, request_id: str) -> MPRequest:
    req = db.get(MPRequest, request_id)
    if req is None:
        raise NotFound("request not found")
    return req


def _own(db: Session, request_id: str, user_id: str) -> MPRequest:
    req = get_request(db, request_id)
    if req.author_id != user_id:
        raise NotFound("request not found")  # do not reveal existence
    return req


def ping_next(db: Session, req: MPRequest, now: datetime | None = None, limit: int | None = None) -> list[MPPing]:
    """Ping the next best batch. Skips author, blocked, opted-out, already-pinged and capped people."""
    now = now or utcnow()
    n = limit or req.batch_size
    already = set(db.execute(select(MPPing.user_id).where(MPPing.request_id == req.id)).scalars().all())
    exclude = {req.author_id} | blocked_ids(db, req.author_id) | already
    out: list[MPPing] = []
    hits = search_people(db, request_text(req), exclude, n * 6 + 10)
    for hit in hits:
        if len(out) >= n:
            break
        uid = hit["user_id"]
        if uid in exclude or not _eligible(db, uid) or is_blocked(db, req.author_id, uid):
            continue
        if pings_this_week(db, uid, now) >= WEEKLY_PING_CAP:
            continue
        out.append(_ping(db, req, uid, hit.get("why", ""), float(hit.get("score", 0.0)), None, now))
        exclude.add(uid)
    req.waves += 1
    req.last_pinged_at = now
    db.flush()
    return out


def _ping(db: Session, req: MPRequest, uid: str, why: str, score: float, referred_by: str | None,
          now: datetime) -> MPPing:
    ping = MPPing(request_id=req.id, user_id=uid, why=why, score=score, referred_by=referred_by, created_at=now)
    db.add(ping)
    db.flush()
    if referred_by:
        ref = db.get(User, referred_by)
        title = f"{ref.display_name if ref else 'Someone'} thinks you could help with a problem"
    else:
        title = "Someone may need your skills"
    notify(db, uid, "missingpiece.ping", title, req.title,
           {"request_id": req.id, "ping_id": ping.id, "referred_by": referred_by})
    return ping


def widen_due(db: Session, now: datetime | None = None) -> int:
    """Ping the next batch for open requests nobody has answered within the window. Returns requests widened."""
    now = now or utcnow()
    cutoff = now - timedelta(hours=WIDEN_AFTER_HOURS)
    widened = 0
    for req in db.execute(select(MPRequest).where(MPRequest.status == "open")).scalars().all():
        last = aware(req.last_pinged_at)
        if last is None or last > cutoff or req.waves >= MAX_WAVES:
            continue
        helping = db.execute(select(func.count()).select_from(MPPing).where(
            MPPing.request_id == req.id, MPPing.status == "helping")).scalar_one()
        if helping:
            continue
        ping_next(db, req, now)
        widened += 1
    return widened


# ---- responses -----------------------------------------------------------------------------

def _my_ping(db: Session, request_id: str, user_id: str) -> MPPing:
    ping = db.execute(select(MPPing).where(MPPing.request_id == request_id, MPPing.user_id == user_id)).scalar_one_or_none()
    if ping is None:
        raise NotFound("request not found")
    return ping


def respond(db: Session, request_id: str, user_id: str, response: str, note: str = "") -> MPPing:
    if response not in ("help", "decline"):
        raise BadRequest("response must be help or decline")
    ping = _my_ping(db, request_id, user_id)
    req = get_request(db, request_id)
    if req.status != "open":
        raise Conflict("request is no longer open")
    if response == "help":
        check_text(note)
    ping.status = "helping" if response == "help" else "declined"
    ping.note = note if response == "help" else ""
    ping.responded_at = utcnow()
    db.flush()
    if response == "help":
        who = db.get(User, user_id)
        notify(db, req.author_id, "missingpiece.helper", f"{who.display_name if who else 'Someone'} can help",
               req.title, {"request_id": req.id, "helper_id": user_id})
    return ping


def refer(db: Session, request_id: str, referrer_id: str, target_id: str) -> MPPing:
    ping = _my_ping(db, request_id, referrer_id)
    req = get_request(db, request_id)
    if req.status != "open":
        raise Conflict("request is no longer open")
    if target_id in (req.author_id, referrer_id):
        raise BadRequest("cannot refer that person")
    if db.execute(select(MPPing.id).where(MPPing.request_id == request_id, MPPing.user_id == target_id)).first():
        raise Conflict("already pinged")
    if is_blocked(db, req.author_id, target_id) or is_blocked(db, referrer_id, target_id) or not _eligible(db, target_id):
        raise BadRequest("that person cannot be referred")
    if pings_this_week(db, target_id) >= WEEKLY_PING_CAP:
        raise Conflict("that person has reached their weekly limit of pings")
    if ping.status == "pinged":
        ping.status = "declined"
        ping.responded_at = utcnow()
    return _ping(db, req, target_id, f"Referred by a colleague who was asked about: {req.title}", 0.0, referrer_id, utcnow())


def helpers(db: Session, request_id: str, author_id: str) -> list[dict]:
    _own(db, request_id, author_id)
    rows = db.execute(select(MPPing).where(MPPing.request_id == request_id, MPPing.status == "helping")
                      .order_by(MPPing.score.desc())).scalars().all()
    return [{"user_id": r.user_id, "note": r.note, "why": r.why, "score": r.score, "referred_by": r.referred_by,
             "responded_at": r.responded_at} for r in rows]


def _helper_ping(db: Session, req: MPRequest, helper_id: str) -> MPPing:
    ping = db.execute(select(MPPing).where(MPPing.request_id == req.id, MPPing.user_id == helper_id,
                                           MPPing.status == "helping")).scalar_one_or_none()
    if ping is None:
        raise BadRequest("that person has not offered to help")
    return ping


def connect_data(db: Session, request_id: str, author_id: str, helper_id: str) -> dict:
    """Data for the client to call the requests API. Nothing is sent here."""
    req = _own(db, request_id, author_id)
    ping = _helper_ping(db, req, helper_id)
    if is_blocked(db, author_id, helper_id):
        raise Forbidden("blocked")
    return {"to_user_id": helper_id, "context": "missingpiece", "request_id": req.id,
            "message": f"Re: {req.title}. You offered to help; I'd like to connect." + (f" Your note: {ping.note}" if ping.note else "")}


def invite_to_group(db: Session, request_id: str, author_id: str, helper_id: str, group_id: str) -> dict:
    req = _own(db, request_id, author_id)
    _helper_ping(db, req, helper_id)
    groups.require_group_admin(db, group_id, author_id)
    if is_blocked(db, author_id, helper_id):
        raise Forbidden("blocked")
    groups.add_member(db, group_id, helper_id)
    notify(db, helper_id, "missingpiece.invited", "You were added to a group", req.title,
           {"request_id": req.id, "group_id": group_id})
    return {"group_id": group_id, "user_id": helper_id}


def close_request(db: Session, request_id: str, author_id: str, helper_id: str | None = None, note: str = "") -> MPRequest:
    req = _own(db, request_id, author_id)
    if req.status != "open":
        raise Conflict("request already closed")
    req.closed_at = utcnow()
    req.resolution_note = note
    if helper_id:
        _helper_ping(db, req, helper_id)
        req.status, req.helper_id = "resolved", helper_id
        events.publish(db, "missingpiece.resolved",
                       {"request_id": req.id, "author_id": req.author_id, "helper_id": helper_id})
    else:
        req.status = "closed"
    db.flush()
    return req


# ---- listing -------------------------------------------------------------------------------

def view(req: MPRequest, include_private: bool = False) -> dict:
    d = {"id": req.id, "author_id": req.author_id, "group_id": req.group_id, "title": req.title,
         "description": req.description, "skills": req.skills, "field": req.field, "offers": req.offers,
         "visibility": req.visibility, "status": req.status, "created_at": req.created_at}
    if include_private:
        d.update(helper_id=req.helper_id, waves=req.waves, resolution_note=req.resolution_note)
    return d


def list_mine(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(MPRequest).where(MPRequest.author_id == user_id).order_by(MPRequest.created_at.desc())).scalars().all()
    return [view(r, True) for r in rows]


def board(db: Session, viewer_id: str, limit: int = 50) -> list[dict]:
    blocked = blocked_ids(db, viewer_id)
    rows = db.execute(select(MPRequest).where(MPRequest.visibility == "board", MPRequest.status == "open")
                      .order_by(MPRequest.created_at.desc()).limit(limit * 2)).scalars().all()
    return [view(r) for r in rows if r.author_id not in blocked][:limit]


def inbox(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(MPPing, MPRequest).join(MPRequest, MPRequest.id == MPPing.request_id)
                      .where(MPPing.user_id == user_id).order_by(MPPing.created_at.desc())).all()
    blocked = blocked_ids(db, user_id)
    return [{**view(r), "ping_id": p.id, "why": p.why, "my_status": p.status, "referred_by": p.referred_by}
            for p, r in rows if r.author_id not in blocked]


def get_visible(db: Session, request_id: str, user_id: str) -> dict:
    req = get_request(db, request_id)
    if req.author_id == user_id:
        return view(req, True)
    pinged = db.execute(select(MPPing.id).where(MPPing.request_id == request_id, MPPing.user_id == user_id)).first()
    if (req.visibility == "board" and req.status == "open") or pinged:
        if is_blocked(db, req.author_id, user_id):
            raise NotFound("request not found")
        return view(req)
    raise NotFound("request not found")
