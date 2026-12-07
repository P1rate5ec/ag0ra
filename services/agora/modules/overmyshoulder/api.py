"""Functions other modules may call (import lazily)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import service
from .models import Helper, HelpRequest, Ping, Rating


def request_view(req: HelpRequest, viewer_id: str | None = None) -> dict[str, Any]:
    full = viewer_id is None or viewer_id in (req.requester_id, req.helper_id)
    return {
        "id": req.id, "state": req.state, "instrument": req.instrument, "instrument_tags": req.instrument_tags,
        "problem": req.problem, "urgency": req.urgency, "languages": req.languages, "wave": req.wave,
        "requester_id": req.requester_id if full else None, "helper_id": req.helper_id if full else None,
        "you_are_helper": viewer_id is not None and viewer_id == req.helper_id,
        "next_wave_at": req.next_wave_at.isoformat() if req.next_wave_at else None,
        "recording_allowed": service.recording_allowed(req), "fallback": req.fallback if full else {},
        "notices": service.NOTICES, "created_at": req.created_at.isoformat() if req.created_at else None,
    }


def helper_view(h: Helper) -> dict[str, Any]:
    return {"user_id": h.user_id, "skills_text": h.skills_text, "instruments": h.instruments, "evidence": h.evidence,
            "languages": h.languages, "timezone": h.timezone, "windows": h.windows, "active": h.active,
            "on_call_until": h.on_call_until.isoformat() if h.on_call_until else None,
            "sessions": h.sessions_count, "no_shows": h.no_show_count,
            "rating": round(h.rating_sum / h.rating_count, 2) if h.rating_count else None}


def request_help(db: Session, requester_id: str, instrument: str, problem: str, urgency: str = "normal",
                 languages: list[str] | None = None) -> dict[str, Any]:
    """Open a bench-help request and ping the first wave of helpers."""
    return request_view(service.create_request(db, requester_id, instrument, problem, urgency, languages))


def status(db: Session, request_id: str) -> dict[str, Any]:
    """No permission check: callers pass only requests their user owns."""
    req = service.get_request(db, request_id)
    service.advance(db, req)
    return request_view(req)


def advance_due(db: Session, now: datetime | None = None) -> int:
    """Worker hook: send the next wave for requests whose wave timed out."""
    return service.advance_due(db, now)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    h = service.get_helper(db, user_id)
    reqs = db.execute(select(HelpRequest).where(or_(HelpRequest.requester_id == user_id, HelpRequest.helper_id == user_id))).scalars()
    pings = db.execute(select(Ping).where(Ping.helper_id == user_id)).scalars()
    ratings = db.execute(select(Rating).where(or_(Rating.rater_id == user_id, Rating.ratee_id == user_id))).scalars()
    return {
        "helper_profile": helper_view(h) if h else None,
        "requests": [request_view(r, user_id) for r in reqs],
        "pings": [{"request_id": p.request_id, "wave": p.wave, "status": p.status} for p in pings],
        "ratings": [{"request_id": r.request_id, "given": r.rater_id == user_id, "stars": r.stars,
                     "note": r.note if r.rater_id == user_id else ""} for r in ratings],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    h = service.get_helper(db, user_id)
    if h:
        db.delete(h)
    for r in db.execute(select(HelpRequest).where(HelpRequest.requester_id == user_id)).scalars():
        r.problem, r.instrument = "[deleted]", "[deleted]"
        if r.state in ("dispatching", "matched"):
            r.state, r.next_wave_at = "cancelled", None
    for r in db.execute(select(HelpRequest).where(HelpRequest.helper_id == user_id, HelpRequest.state == "matched")).scalars():
        r.state = "cancelled"
    for p in db.execute(select(Ping).where(Ping.helper_id == user_id, Ping.status == "pinged")).scalars():
        p.status = "closed"
    for rt in db.execute(select(Rating).where(Rating.rater_id == user_id)).scalars():
        rt.note = ""
    db.flush()


# Picked up by agora.worker: send the next wave when a wave times out.
PERIODIC_JOBS = [("overmyshoulder.advance_due", advance_due, 30)]
