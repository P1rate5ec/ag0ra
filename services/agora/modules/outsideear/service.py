"""Outside Ear: advisers, requests and arm's-length matching."""
from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import crypto
from .models import Adviser, Conversation, EarRequest, Offer
from .ties import TieInfo, excluded, resolve_named

log = logging.getLogger("agora.outsideear")
NOT_FOUND = "not found"
OFFERS_PER_ROUND = 3
SENIOR_STAGES = {"faculty", "industry", "senior", "emeritus", "staff_scientist"}
FRAMING = ("This is personal advice from a fellow researcher, not legal, medical, HR or union counsel. "
           "Advisers are volunteers with no detectable ties to the people you named, but they are not professionals "
           "and cannot act for you. Avoid names and details that would identify anyone.")
CRISIS = ("If you are in danger or thinking about harming yourself, contact local emergency services now. "
          "[Placeholder: crisis lines and institutional ombuds resources per country, to be supplied before launch.]")


def persona(db: Session, user_id: str) -> dict[str, Any] | None:
    try:
        from agora.modules.profile import api as profile_api

        p = profile_api.persona_for(db, user_id)
    except Exception:  # noqa: BLE001
        return None
    return {"pen_name": p.get("pen_name", ""), "badges": list(p.get("badges") or [])} if p else None


def require_persona(db: Session, user_id: str) -> dict[str, Any]:
    p = persona(db, user_id)
    if p is None:
        raise BadRequest("set and enable a pen name in your profile first")
    return p


def blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod_api

        return mod_api.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001
        return False


def check_text(text: str) -> None:
    try:
        from agora.modules.moderation import api as mod_api

        ok = mod_api.check_text(text)[0]
    except Exception:  # noqa: BLE001
        ok = True
    if not ok:
        raise BadRequest("text was not accepted by the content filter; please rephrase")


def rate_ok(db: Session, user_id: str, action: str, limit: int, per: int) -> bool:
    try:
        from agora.modules.moderation import api as mod_api

        return mod_api.allow_action(db, user_id, f"outsideear.{action}", limit, per)
    except Exception:  # noqa: BLE001
        return True


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(t) > 2}


# ---------------------------------------------------------------- advisers
def is_senior(db: Session, user_id: str) -> bool:
    try:
        from agora.modules.profile import api as profile_api

        prof = profile_api.get_profile(db, user_id) or {}
    except Exception:  # noqa: BLE001
        prof = {}
    return (prof.get("career_stage") or "") in SENIOR_STAGES


def volunteer(db: Session, user_id: str, topics: list[str], capacity: int, active: bool) -> Adviser:
    if not is_senior(db, user_id):
        raise BadRequest("advisers must be senior researchers (career stage faculty, industry or staff scientist)")
    require_persona(db, user_id)
    topics = [t.strip() for t in topics if t.strip()][:20]
    if not topics or not 1 <= capacity <= 20:
        raise BadRequest("give at least one topic and a monthly capacity of 1 to 20")
    adv = db.execute(select(Adviser).where(Adviser.user_id == user_id)).scalar_one_or_none()
    if adv is None:
        adv = Adviser(user_id=user_id)
        db.add(adv)
    adv.topics, adv.monthly_capacity, adv.active = topics, capacity, active
    db.flush()
    return adv


def adviser_view(a: Adviser) -> dict[str, Any]:
    return {"topics": a.topics, "monthly_capacity": a.monthly_capacity, "active": a.active}


def _month() -> str:
    return utcnow().strftime("%Y-%m")


def has_capacity(db: Session, adv: Adviser) -> bool:
    used = db.execute(select(func.count()).select_from(Conversation).where(
        Conversation.adviser_id == adv.user_id, Conversation.month == _month())).scalar_one()
    return adv.active and used < adv.monthly_capacity


# ---------------------------------------------------------------- requests and matching
def create_request(db: Session, user_id: str, situation: str, topics: str, named_parties: list[str]) -> EarRequest:
    require_persona(db, user_id)
    situation = (situation or "").strip()
    if not 20 <= len(situation) <= 4000 or not topics.strip():
        raise BadRequest("describe the situation (20 to 4000 characters) and the topics")
    check_text(situation)
    if not rate_ok(db, user_id, "request", 3, 7 * 86400):
        raise Conflict("too many requests this week")
    parties = [p.strip()[:200] for p in named_parties if p and p.strip()][:20]
    req = EarRequest(requester_id=user_id, topics=topics.strip()[:500], situation_enc=crypto.enc(situation),
                     named_parties_enc=crypto.enc_json(parties))
    db.add(req)
    db.flush()
    offer_next(db, req)
    return req


def eligible_advisers(db: Session, req: EarRequest) -> list[str]:
    already = set(db.execute(select(Offer.adviser_id).where(Offer.request_id == req.id)).scalars())
    advisers = {a.user_id: a for a in db.execute(select(Adviser).where(Adviser.active.is_(True))).scalars()}
    scores: dict[str, float] = {}
    try:
        from agora.modules.matching import api as matching_api

        for hit in matching_api.search_people(db, req.topics, exclude_user_ids=[req.requester_id], limit=100):
            if hit["user_id"] in advisers:
                scores[hit["user_id"]] = float(hit.get("score") or 0)
    except Exception:  # noqa: BLE001
        log.debug("outsideear: matching unavailable, topic overlap only")
    want = _tokens(req.topics)
    for uid, adv in advisers.items():
        overlap = len(want & _tokens(" ".join(adv.topics)))
        if overlap:
            scores[uid] = scores.get(uid, 0.0) + overlap
    named = resolve_named(db, crypto.dec_json(req.named_parties_enc))
    ties = TieInfo(db)
    out = []
    for uid in sorted(scores, key=lambda u: -scores[u]):
        if uid == req.requester_id or uid in already or not has_capacity(db, advisers[uid]):
            continue
        user = db.get(User, uid)
        if user is None or user.status != "active" or user.is_agent or blocked(db, uid, req.requester_id):
            continue
        if excluded(db, ties, uid, req.requester_id, named):
            continue
        out.append(uid)
    return out


def offer_next(db: Session, req: EarRequest) -> int:
    picks = eligible_advisers(db, req)[:OFFERS_PER_ROUND]
    for uid in picks:
        off = Offer(request_id=req.id, adviser_id=uid)
        db.add(off)
        db.flush()
        notify(db, uid, "outsideear.offer", "A junior researcher is asking for confidential advice", "",
               {"offer_id": off.id})
    if not picks:
        pending = db.execute(select(Offer).where(Offer.request_id == req.id, Offer.status == "pending")).first()
        if pending is None and req.status == "matching":
            req.status = "no_match"
    db.flush()
    return len(picks)


def get_own_request(db: Session, user_id: str, request_id: str) -> EarRequest:
    req = db.get(EarRequest, request_id)
    if req is None or req.requester_id != user_id:
        raise NotFound(NOT_FOUND)
    return req


def request_view(db: Session, req: EarRequest) -> dict[str, Any]:
    conv = db.execute(select(Conversation.id).where(Conversation.request_id == req.id)).scalar_one_or_none()
    # Never the named parties, and never how many advisers were offered or passed.
    return {"id": req.id, "topics": req.topics, "situation": crypto.dec(req.situation_enc), "status": req.status,
            "conversation_id": conv, "framing": FRAMING, "crisis": CRISIS}


def my_requests(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(EarRequest).where(EarRequest.requester_id == user_id)).scalars().all()
    return [request_view(db, r) for r in rows]


def close_request(db: Session, user_id: str, request_id: str) -> None:
    req = get_own_request(db, user_id, request_id)
    req.status = "closed"
    for off in db.execute(select(Offer).where(Offer.request_id == req.id, Offer.status == "pending")).scalars():
        off.status = "withdrawn"
    db.flush()


def _live_offer(db: Session, user_id: str, offer_id: str) -> tuple[Offer, EarRequest]:
    off = db.get(Offer, offer_id)
    req = db.get(EarRequest, off.request_id) if off is not None else None
    if off is None or req is None or off.adviser_id != user_id or off.status != "pending" or req.status != "matching":
        raise NotFound(NOT_FOUND)
    return off, req


def offers_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(Offer).where(Offer.adviser_id == user_id, Offer.status == "pending")).scalars().all()
    out = []
    for off in rows:
        req = db.get(EarRequest, off.request_id)
        if req is None or req.status != "matching":
            continue
        # Anonymised: no pen name, no requester id, no named parties until the adviser accepts.
        out.append({"offer_id": off.id, "topics": req.topics, "situation": crypto.dec(req.situation_enc),
                    "framing": FRAMING})
    return out
