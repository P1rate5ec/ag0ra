"""Logic for "Who Has This Data?": private catalogues, no-names search, Doorman requests, reveal and optional deal."""
from __future__ import annotations

import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.db import cosine
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import DataCard, DataHit, DataRequest, DataSearch

log = logging.getLogger("agora.datafinder")

SIZE_BUCKETS = ("small", "medium", "large", "very_large")
ACCESS_TERMS = ("open", "on_request", "collaboration", "paid", "restricted")
RIGHTS = ("group", "institution", "unclear")
SEARCHES_PER_DAY = 10
REQUESTS_PER_DAY = 10
MIN_SIMILARITY = 0.2
MAX_RESULTS = 20


def _card_text(c: DataCard) -> str:
    return " ".join([c.modality, c.organism, *map(str, c.conditions or [])])


def _card_out(c: DataCard) -> dict:
    return {"id": c.id, "group_id": c.group_id, "modality": c.modality, "organism": c.organism,
            "size_bucket": c.size_bucket, "conditions": c.conditions, "access_terms": c.access_terms,
            "rights_status": c.rights_status, "active": c.active}


def _descriptor(c: DataCard) -> dict:
    return {"modality": c.modality, "organism": c.organism, "size_bucket": c.size_bucket,
            "conditions": c.conditions, "access_terms": c.access_terms}


def add_card(db: Session, group_id: str, user_id: str, modality: str, organism: str, size_bucket: str,
             conditions: list[str], access_terms: str, rights_status: str = "unclear") -> dict:
    core_groups.require_member(db, group_id, user_id)
    if size_bucket not in SIZE_BUCKETS:
        raise BadRequest(f"size_bucket must be one of {', '.join(SIZE_BUCKETS)}")
    if access_terms not in ACCESS_TERMS:
        raise BadRequest(f"access_terms must be one of {', '.join(ACCESS_TERMS)}")
    if rights_status not in RIGHTS:
        raise BadRequest(f"rights_status must be one of {', '.join(RIGHTS)}")
    c = DataCard(group_id=group_id, created_by=user_id, modality=modality.strip()[:100], organism=organism.strip()[:100],
                 size_bucket=size_bucket, conditions=[x.strip()[:100] for x in conditions if x.strip()][:10],
                 access_terms=access_terms, rights_status=rights_status, active=True)
    c.vector = embed_one(_card_text(c))
    db.add(c)
    db.flush()
    return _card_out(c)


def list_cards(db: Session, group_id: str, user_id: str) -> list[dict]:
    core_groups.require_member(db, group_id, user_id)
    return [_card_out(c) for c in db.execute(select(DataCard).where(DataCard.group_id == group_id)).scalars()]


def retire_card(db: Session, card_id: str, user_id: str) -> dict:
    c = db.get(DataCard, card_id)
    if c is None or not core_groups.is_member(db, c.group_id, user_id):
        raise NotFound("card not found")
    c.active = False
    db.flush()
    return _card_out(c)


def _blocked_groups(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation import api as moderation

        blocked = moderation.blocked_ids(db, user_id)
    except Exception:  # noqa: BLE001 - moderation unavailable: no extra filtering
        return set()
    if not blocked:
        return set()
    out = set()
    for gid in set(db.execute(select(DataCard.group_id).where(DataCard.active.is_(True))).scalars()):
        if blocked & set(core_groups.member_ids(db, gid)):
            out.add(gid)
    return out


def search(db: Session, user_id: str, text: str, modality: str | None = None, organism: str | None = None) -> dict:
    since = utcnow() - timedelta(days=1)
    n = db.execute(select(func.count()).select_from(DataSearch).where(
        DataSearch.searcher_id == user_id, DataSearch.created_at >= since)).scalar_one()
    if n >= SEARCHES_PER_DAY:
        raise HTTPException(status_code=429, detail=f"at most {SEARCHES_PER_DAY} searches per day")
    s = DataSearch(searcher_id=user_id, query=text.strip()[:2000])
    db.add(s)
    db.flush()
    exclude = {g.id for g in core_groups.groups_of(db, user_id)} | _blocked_groups(db, user_id)
    qvec = embed_one(" ".join(filter(None, [text, modality, organism])))
    scored = []
    for c in db.execute(select(DataCard).where(DataCard.active.is_(True))).scalars():
        if c.group_id in exclude or c.vector is None:
            continue
        if modality and modality.strip().lower() not in c.modality.lower():
            continue
        if organism and organism.strip().lower() not in c.organism.lower():
            continue
        sim = cosine(qvec, c.vector)
        if sim >= MIN_SIMILARITY:
            scored.append((sim, c))
    scored.sort(key=lambda p: p[0], reverse=True)
    results = []
    for _, c in scored[:MAX_RESULTS]:
        hit = DataHit(search_id=s.id, searcher_id=user_id, card_id=c.id)
        db.add(hit)
        db.flush()
        results.append({"ref": hit.id, **_descriptor(c)})  # no group, no card id, no score
    return {"search_id": s.id, "count": len(results), "datasets": results,
            "note": "Groups are not named. Send a request; each group decides whether to reveal itself."}


def request(db: Session, hit_id: str, user_id: str, message: str) -> dict:
    hit = db.get(DataHit, hit_id)
    if hit is None or hit.searcher_id != user_id:
        raise NotFound("result not found")
    if db.execute(select(DataRequest.id).where(DataRequest.hit_id == hit_id)).first():
        raise Conflict("already requested")
    since = utcnow() - timedelta(days=1)
    n = db.execute(select(func.count()).select_from(DataRequest).where(
        DataRequest.searcher_id == user_id, DataRequest.created_at >= since)).scalar_one()
    if n >= REQUESTS_PER_DAY:
        raise HTTPException(status_code=429, detail=f"at most {REQUESTS_PER_DAY} requests per day")
    c = db.get(DataCard, hit.card_id)
    if c is None or not c.active:
        raise NotFound("dataset no longer listed")
    try:
        from agora.modules.moderation import api as moderation

        allowed, reasons = moderation.check_text(message)
        if not allowed:
            raise BadRequest("message not allowed: " + ", ".join(reasons))
    except ImportError:
        pass
    r = DataRequest(hit_id=hit_id, searcher_id=user_id, card_id=c.id, group_id=c.group_id,
                    message=message.strip()[:2000], status="pending")
    db.add(r)
    db.flush()
    for uid in core_groups.member_ids(db, c.group_id, humans_only=True):
        notify(db, uid, "datafinder.request", "Someone is looking for data your group holds",
               "Your group decides whether to reveal itself.", {"group_id": c.group_id, "request_id": r.id})
    return searcher_view(db, r)


def searcher_view(db: Session, r: DataRequest) -> dict:
    c = db.get(DataCard, r.card_id)
    out = {"id": r.id, "status": r.status, "dataset": _descriptor(c) if c else None, "deal_id": r.deal_id,
           "summary": " · ".join(x for x in (c.modality, c.organism, c.size_bucket) if x) if c else "",
           "message": r.message}
    if r.status == "revealed":
        g = core_groups.get_group(db, r.group_id)
        out.update(group={"id": g.id, "name": g.name}, conversation_group_id=r.conversation_group_id)
    return out


def my_requests(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(DataRequest).where(DataRequest.searcher_id == user_id)).scalars()
    return [searcher_view(db, r) for r in rows]


def _group_view(db: Session, r: DataRequest) -> dict:
    u = db.get(User, r.searcher_id)
    persona = None
    try:
        from agora.modules.profile import api as profile

        persona = profile.persona_for(db, r.searcher_id)
    except Exception:  # noqa: BLE001
        persona = None
    c = db.get(DataCard, r.card_id)
    return {"id": r.id, "status": r.status, "card": _card_out(c) if c else None, "message": r.message,
            "message_is_untrusted": True, "searcher": {"user_id": r.searcher_id,
                                                       "display_name": u.display_name if u else "", "persona": persona},
            "conversation_group_id": r.conversation_group_id, "deal_id": r.deal_id}


def inbox(db: Session, group_id: str, user_id: str) -> list[dict]:
    core_groups.require_member(db, group_id, user_id)
    rows = db.execute(select(DataRequest).where(DataRequest.group_id == group_id)
                      .order_by(DataRequest.created_at.desc())).scalars()
    return [_group_view(db, r) for r in rows]


def _request_for_member(db: Session, request_id: str, user_id: str) -> DataRequest:
    r = db.get(DataRequest, request_id)
    if r is None or not core_groups.is_member(db, r.group_id, user_id):
        raise NotFound("request not found")
    return r


def decide(db: Session, request_id: str, user_id: str, reveal: bool) -> dict:
    r = _request_for_member(db, request_id, user_id)
    if r.status != "pending":
        raise Conflict("already decided")
    r.decided_by = user_id
    if not reveal:
        r.status = "declined"  # the searcher only learns "declined", never who
        db.flush()
        return _group_view(db, r)
    r.status = "revealed"
    c = db.get(DataCard, r.card_id)
    conv = core_groups.create_group(db, f"Data: {c.modality if c else 'dataset'}"[:200], user_id, [r.searcher_id],
                                    description="Private conversation opened from Who Has This Data?",
                                    kind="datafinder_conversation", meta={"datafinder_request_id": r.id})
    r.conversation_group_id = conv.id
    db.flush()
    notify(db, r.searcher_id, "datafinder.revealed", "A group revealed itself for your data request",
           "A private conversation is open.", {"request_id": r.id, "group_id": conv.id})
    return _group_view(db, r)


def propose_deal(db: Session, request_id: str, user_id: str, title: str, amount_minor: int, currency: str) -> dict:
    """Optional: the revealed group proposes a draft deal (escrow, test mode; Agora never holds the money)."""
    r = _request_for_member(db, request_id, user_id)
    if r.status != "revealed":
        raise Conflict("the group must reveal itself first")
    if r.deal_id:
        raise Conflict("a deal already exists")
    try:
        from agora.modules.escrow import api as escrow
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="deals are not available") from exc
    deal = escrow.create_deal(db, user_id, user_id, title, [{"amount_minor": amount_minor, "description": "Data access",
                              "condition": "both_sign_off"}], buyer_id=r.searcher_id, purpose="dataset",
                              currency=currency)
    r.deal_id = deal["id"]
    db.flush()
    return _group_view(db, r)
