"""Over My Shoulder: help request -> ranked waves of pings -> first to accept gets a private video room."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import dispatch, jitsi
from .models import Helper, HelpRequest, Ping, Rating

WAVE_MINUTES = {"high": 2, "normal": 5, "low": 15}
MAX_WAVES = 4
MAX_ON_CALL_MINUTES = 240
REQUEST_LIMIT, REQUEST_WINDOW = 5, 3600
NOTICES = {
    "privacy": "Do not show patient data or anything identifying a person on camera.",
    "unpublished": "Unpublished results you show are shared at your own choice; the helper is not bound by an NDA unless you agree one.",
    "recording": "Recording is off. It can only be turned on if both of you consent.",
    "advice": "Peer help from a fellow researcher, not a certified service engineer; follow your lab's safety rules.",
}


def _aware(dt: datetime | None, ref: datetime) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=ref.tzinfo)


def _event(db: Session, req: HelpRequest, action: str, actor: str | None) -> None:
    events.publish(db, f"overmyshoulder.{action}", {"request_id": req.id, "requester_id": req.requester_id,
                                                   "helper_id": req.helper_id, "actor_id": actor, "state": req.state})


def get_helper(db: Session, user_id: str) -> Helper | None:
    return db.execute(select(Helper).where(Helper.user_id == user_id)).scalar_one_or_none()


def upsert_helper(db: Session, user_id: str, skills_text: str, instruments: list[str], languages: list[str],
                  timezone: str, windows: list[dict], active: bool = True) -> Helper:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise BadRequest("unknown timezone") from exc
    for w in windows:
        try:
            dispatch._parse_hhmm(w.get("start", "")), dispatch._parse_hhmm(w.get("end", ""))
        except (ValueError, AttributeError) as exc:
            raise BadRequest("windows need start/end as HH:MM") from exc
    h = get_helper(db, user_id)
    if h is None:
        h = Helper(user_id=user_id)
        db.add(h)
    tags = list(dict.fromkeys(dispatch.tags_from(skills_text) + [dispatch.normalise(t) for t in instruments if t.strip()]))[:30]
    h.skills_text, h.instruments, h.languages = skills_text, tags, [lang.lower()[:8] for lang in languages][:10]
    h.timezone, h.windows, h.active = timezone, windows[:14], active
    h.evidence = dispatch.evidence_for(db, user_id, tags)
    db.flush()
    return h


def set_on_call(db: Session, user_id: str, minutes: int) -> Helper:
    h = get_helper(db, user_id)
    if h is None:
        raise NotFound("register as a helper first")
    minutes = max(0, min(minutes, MAX_ON_CALL_MINUTES))
    h.on_call_until = utcnow() + timedelta(minutes=minutes) if minutes else None
    db.flush()
    return h


def create_request(db: Session, requester_id: str, instrument: str, problem: str, urgency: str = "normal",
                   languages: list[str] | None = None) -> HelpRequest:
    if urgency not in WAVE_MINUTES:
        raise BadRequest("urgency must be low, normal or high")
    problem = (problem or "").strip().replace("\n", " ")
    if not problem or len(problem) > 300 or not (instrument or "").strip():
        raise BadRequest("name the instrument and a one-line problem (max 300 characters)")
    try:
        from agora.modules.moderation import api as mod

        ok, reasons = mod.check_text(f"{instrument} {problem}")
        if not ok:
            raise BadRequest("text not allowed: " + ", ".join(reasons))
        if not mod.allow_action(db, requester_id, "overmyshoulder.request", REQUEST_LIMIT, REQUEST_WINDOW):
            raise Conflict("too many help requests; try again later")
    except ImportError:
        pass
    req = HelpRequest(requester_id=requester_id, instrument=instrument.strip()[:200], problem=problem, urgency=urgency,
                      instrument_tags=dispatch.tags_from(instrument), languages=[lang.lower() for lang in (languages or [])][:5])
    db.add(req)
    db.flush()
    _event(db, req, "requested", requester_id)
    send_wave(db, req)
    return req


def send_wave(db: Session, req: HelpRequest, now: datetime | None = None) -> int:
    now = now or utcnow()
    for p in db.execute(select(Ping).where(Ping.request_id == req.id, Ping.status == "pinged")).scalars():
        p.status = "closed"
    picks = dispatch.rank_helpers(db, req, now) if req.wave < MAX_WAVES else []
    if not picks:
        req.state, req.next_wave_at = "unanswered", None
        notify(db, req.requester_id, "overmyshoulder.unanswered", "Nobody who knows this instrument is awake right now",
               "Turn it into a Second Opinion or a Missing Piece request with one tap.", {"request_id": req.id})
        _event(db, req, "unanswered", None)
        return 0
    req.wave += 1
    req.next_wave_at = now + timedelta(minutes=WAVE_MINUTES[req.urgency])
    for c in picks:
        db.add(Ping(request_id=req.id, helper_id=c["user_id"], wave=req.wave))
        notify(db, c["user_id"], "overmyshoulder.ping", f"Bench help needed: {req.instrument}", req.problem,
               {"request_id": req.id, "priority": "high", "urgency": req.urgency})
    db.flush()
    return len(picks)


def get_request(db: Session, request_id: str) -> HelpRequest:
    req = db.get(HelpRequest, request_id)
    if req is None:
        raise NotFound("request not found")
    return req


def ping_of(db: Session, req: HelpRequest, user_id: str) -> Ping | None:
    return db.execute(select(Ping).where(Ping.request_id == req.id, Ping.helper_id == user_id)
                      .order_by(Ping.created_at.desc())).scalars().first()


def advance(db: Session, req: HelpRequest, now: datetime | None = None) -> HelpRequest:
    now = now or utcnow()
    due = _aware(req.next_wave_at, now)
    if req.state == "dispatching" and due and now >= due:
        send_wave(db, req, now)
    return req


def advance_due(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    rows = db.execute(select(HelpRequest).where(HelpRequest.state == "dispatching")).scalars().all()
    n = 0
    for req in rows:
        due = _aware(req.next_wave_at, now)
        if due and now >= due:
            send_wave(db, req, now)
            n += 1
    return n


def accept(db: Session, request_id: str, helper_id: str) -> HelpRequest:
    req = get_request(db, request_id)
    ping = ping_of(db, req, helper_id)
    if ping is None:
        raise NotFound("request not found")
    if req.state != "dispatching" or ping.status != "pinged":
        raise Conflict("someone else already picked up, or the request closed")
    try:
        from agora.modules.moderation import api as mod

        if mod.is_blocked(db, req.requester_id, helper_id):
            raise NotFound("request not found")
    except ImportError:
        pass
    now = utcnow()
    ping.status = "accepted"
    for p in db.execute(select(Ping).where(Ping.request_id == req.id, Ping.status == "pinged")).scalars():
        p.status = "closed"
    req.state, req.helper_id, req.matched_at, req.next_wave_at = "matched", helper_id, now, None
    req.room_name = jitsi.new_room_name()
    req.recording_consent = {}
    notify(db, req.requester_id, "overmyshoulder.matched", "Someone is picking up", "Open the call and point your rear camera at the problem.",
           {"request_id": req.id, "priority": "high"})
    _event(db, req, "matched", helper_id)
    return req


def decline(db: Session, request_id: str, helper_id: str) -> HelpRequest:
    req = get_request(db, request_id)
    ping = ping_of(db, req, helper_id)
    if ping is None:
        raise NotFound("request not found")
    if ping.status == "pinged":
        ping.status = "declined"
        still = db.execute(select(Ping.id).where(Ping.request_id == req.id, Ping.status == "pinged")).first()
        if still is None and req.state == "dispatching":
            send_wave(db, req)
    return req


def _party(req: HelpRequest, user_id: str) -> str:
    if user_id == req.requester_id:
        return "requester"
    if user_id == req.helper_id:
        return "helper"
    raise NotFound("request not found")


def session_for(db: Session, request_id: str, user_id: str) -> dict[str, Any]:
    req = get_request(db, request_id)
    role = _party(req, user_id)
    if req.state != "matched" or not req.room_name:
        raise Conflict("no live session for this request")
    user = db.get(User, user_id)
    rec = recording_allowed(req)
    room = jitsi.room_for(req.room_name, user_id, user.display_name if user else "", moderator=role == "requester", recording=rec)
    return {**room, "role": role, "notices": NOTICES, "instrument": req.instrument, "problem": req.problem}


def recording_allowed(req: HelpRequest) -> bool:
    c = req.recording_consent or {}
    return bool(req.helper_id and c.get(req.requester_id) and c.get(req.helper_id))


def set_recording_consent(db: Session, request_id: str, user_id: str, consent: bool) -> HelpRequest:
    req = get_request(db, request_id)
    _party(req, user_id)
    if req.state != "matched":
        raise Conflict("no live session")
    req.recording_consent = {**(req.recording_consent or {}), user_id: bool(consent)}
    return req


def complete(db: Session, request_id: str, user_id: str) -> HelpRequest:
    req = get_request(db, request_id)
    _party(req, user_id)
    if req.state != "matched":
        raise Conflict("no live session")
    req.state, req.ended_at = "completed", utcnow()
    h = get_helper(db, req.helper_id or "")
    if h:
        h.sessions_count += 1
    _event(db, req, "completed", user_id)
    return req


def no_show(db: Session, request_id: str, requester_id: str) -> HelpRequest:
    """The helper accepted but never joined: count it and dispatch the next wave."""
    req = get_request(db, request_id)
    if req.requester_id != requester_id:
        raise NotFound("request not found")
    if req.state != "matched":
        raise Conflict("no matched helper")
    ping = ping_of(db, req, req.helper_id or "")
    if ping:
        ping.status = "no_show"
    h = get_helper(db, req.helper_id or "")
    if h:
        h.no_show_count += 1
    _event(db, req, "no_show", requester_id)
    req.state, req.helper_id, req.room_name, req.matched_at = "dispatching", None, None, None
    send_wave(db, req)
    return req


def cancel(db: Session, request_id: str, requester_id: str) -> HelpRequest:
    req = get_request(db, request_id)
    if req.requester_id != requester_id:
        raise NotFound("request not found")
    if req.state not in ("dispatching", "matched", "unanswered"):
        raise Conflict("cannot cancel now")
    req.state, req.next_wave_at = "cancelled", None
    for p in db.execute(select(Ping).where(Ping.request_id == req.id, Ping.status == "pinged")).scalars():
        p.status = "closed"
    _event(db, req, "cancelled", requester_id)
    return req


def rate(db: Session, request_id: str, rater_id: str, stars: int, note: str = "", give_assist: bool = False) -> dict[str, Any]:
    req = get_request(db, request_id)
    role = _party(req, rater_id)
    if req.state != "completed":
        raise Conflict("rate after the session")
    if not 1 <= stars <= 5:
        raise BadRequest("stars must be 1-5")
    if db.execute(select(Rating).where(Rating.request_id == req.id, Rating.rater_id == rater_id)).first():
        raise Conflict("already rated")
    ratee = req.helper_id if role == "requester" else req.requester_id
    db.add(Rating(request_id=req.id, rater_id=rater_id, ratee_id=ratee or "", stars=stars, note=note[:1000]))
    if role == "requester":
        h = get_helper(db, ratee or "")
        if h:
            h.rating_sum += stars
            h.rating_count += 1
    assist_id = None
    if give_assist and role == "requester" and ratee:
        text = f"Helped me over my shoulder at the bench with {req.instrument}. {note}".strip()
        assist_id = _give_assist(db, rater_id, ratee, text, req.id)
    db.flush()
    return {"rated": True, "assist_id": assist_id}


def _give_assist(db: Session, giver: str, receiver: str, text: str, context_id: str) -> str | None:
    try:
        from agora.modules.assists import api as assists  # type: ignore[import-not-found]

        res = assists.give(db, giver, receiver, text, context_kind="other", context_id=context_id)
    except Exception:  # noqa: BLE001
        return None
    return res.get("id") if isinstance(res, dict) else (str(res) if res else None)


def fallbacks(db: Session, request_id: str, requester_id: str) -> dict[str, Any]:
    """Payloads for one-tap conversion when nobody is awake."""
    req = get_request(db, request_id)
    if req.requester_id != requester_id:
        raise NotFound("request not found")
    question = f"[{req.instrument}] {req.problem}"
    return {
        "secondopinion": {"api": "secondopinion.api.escalate", "route": "POST /v1/secondopinion/escalations",
                          "payload": {"question": question, "context_kind": "overmyshoulder", "context_id": req.id,
                                      "confidential": True}},
        "missingpiece": {"route": "POST /v1/missingpiece/requests",
                         "payload": {"title": f"Hands-on help with {req.instrument}"[:300], "description": req.problem,
                                     "skills": req.instrument_tags[:20], "field": "", "offers": [], "visibility": "targeted"}},
    }


def to_secondopinion(db: Session, request_id: str, requester_id: str) -> dict[str, Any]:
    fb = fallbacks(db, request_id, requester_id)["secondopinion"]["payload"]
    req = get_request(db, request_id)
    try:
        from agora.modules.secondopinion import api as so
    except ImportError as exc:
        raise Conflict("Second Opinion is not available") from exc
    esc = so.escalate(db, requester_id, fb["question"], fb["context_kind"], fb["context_id"], confidential=True)
    req.fallback = {**(req.fallback or {}), "secondopinion": esc["id"]}
    if req.state == "dispatching":
        req.state, req.next_wave_at = "cancelled", None
    return esc

