from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import GroupMember, User
from agora.core.notify import notify

from .models import Assist

MIN_TEXT = 40
MAX_TEXT = 1500
PER_DAY = 5
PAIR_COOLDOWN_DAYS = 7
RECIPROCAL_WINDOW_DAYS = 30
CONTEXT_KINDS = {"paper", "project", "missingpiece", "secondopinion", "other"}
WEIGHT_RECIPROCAL = 0.25
WEIGHT_SAME_GROUP = 0.5


def _verified_human(user: User | None) -> bool:
    return bool(user and not user.is_agent and user.status == "active" and (user.age_checked or user.adult_confirmed))


def _shared_group(db: Session, a: str, b: str) -> str | None:
    ga = select(GroupMember.group_id).where(GroupMember.user_id == a, GroupMember.left_at.is_(None))
    return db.execute(
        select(GroupMember.group_id).where(
            GroupMember.user_id == b, GroupMember.left_at.is_(None), GroupMember.group_id.in_(ga)
        ).limit(1)
    ).scalar_one_or_none()


def _fields_of(db: Session, user_id: str) -> list[str]:
    try:
        from agora.modules.matching import api as matching_api

        return sorted(matching_api.fields_of(db, user_id))
    except Exception:  # noqa: BLE001 - matching may be missing
        return []


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return mod.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001
        return False


def give(db: Session, giver_id: str, receiver_id: str, text: str, context_kind: str | None = None,
         context_id: str | None = None, link: str | None = None) -> dict[str, Any]:
    text = (text or "").strip()
    if giver_id == receiver_id:
        raise BadRequest("you cannot give yourself an assist")
    giver, receiver = db.get(User, giver_id), db.get(User, receiver_id)
    if not _verified_human(giver):
        raise Forbidden("only verified human members can give assists")
    if receiver is None or receiver.status != "active" or receiver.is_agent:
        raise NotFound("receiver not found")
    if _blocked(db, giver_id, receiver_id):
        raise NotFound("receiver not found")
    if len(text) < MIN_TEXT:
        raise BadRequest(f"say what the help was and what it unblocked (at least {MIN_TEXT} characters)")
    if len(text) > MAX_TEXT:
        raise BadRequest("too long")
    if context_kind is not None and context_kind not in CONTEXT_KINDS:
        raise BadRequest("unknown context_kind")
    if link is not None and not link.startswith(("https://", "http://", "doi:", "10.")):
        raise BadRequest("link must be a URL or DOI")
    try:
        from agora.modules.moderation import api as mod

        ok, reasons = mod.check_text(text)
        if not ok:
            raise BadRequest("text not allowed: " + ", ".join(reasons))
    except ImportError:
        pass
    now = utcnow()
    day = db.execute(select(func.count()).select_from(Assist).where(
        Assist.giver_id == giver_id, Assist.created_at >= now - timedelta(days=1))).scalar_one()
    if day >= PER_DAY:
        raise _rate_limited()
    pair = db.execute(select(func.count()).select_from(Assist).where(
        Assist.giver_id == giver_id, Assist.receiver_id == receiver_id,
        Assist.created_at >= now - timedelta(days=PAIR_COOLDOWN_DAYS))).scalar_one()
    if pair:
        raise Conflict("you already thanked this person recently")

    back = db.execute(select(Assist).where(
        Assist.giver_id == receiver_id, Assist.receiver_id == giver_id,
        Assist.created_at >= now - timedelta(days=RECIPROCAL_WINDOW_DAYS))).scalars().all()
    reciprocal = bool(back)
    group_id = _shared_group(db, giver_id, receiver_id)
    weight = 1.0
    if reciprocal:
        weight *= WEIGHT_RECIPROCAL
        for b in back:
            b.reciprocal, b.weight = True, min(b.weight, WEIGHT_RECIPROCAL)
    if group_id:
        weight *= WEIGHT_SAME_GROUP
    row = Assist(giver_id=giver_id, receiver_id=receiver_id, text=text, context_kind=context_kind,
                 context_id=context_id, link=link, help_kind=context_kind or "general",
                 giver_fields=_fields_of(db, giver_id), same_group=bool(group_id), reciprocal=reciprocal,
                 weight=weight, created_at=now)
    db.add(row)
    db.flush()
    canonical = json.dumps({
        "v": 1, "type": "agora.assist", "id": row.id, "giver_id": giver_id, "receiver_id": receiver_id,
        "text": text, "context_kind": context_kind, "context_id": context_id, "link": link,
        "created_at": now.isoformat()}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    row.canonical = canonical
    row.sha256 = hashlib.sha256(canonical.encode()).hexdigest()
    try:
        from agora.modules.seal import api as seal_api

        row.seal_id = seal_api.seal_payload(db, giver_id, canonical.encode(), "assist", {"assist_id": row.id})["seal_id"]
    except Exception:  # noqa: BLE001 - seal unavailable: keep the hash, no timestamp
        row.seal_id = None
    db.flush()
    notify(db, receiver_id, "assist.received", "Someone thanked you for your help",
           "Open it to accept it and choose whether it shows on your profile.", {"assist_id": row.id})
    events.publish(db, "assists.given", {"assist_id": row.id, "giver_id": giver_id, "receiver_id": receiver_id})
    return to_dict(row)


def _rate_limited():
    from fastapi import HTTPException

    return HTTPException(status_code=429, detail="assist rate limit reached; try again tomorrow")


def to_dict(a: Assist, include_seal: bool = True) -> dict[str, Any]:
    d = {"id": a.id, "giver_id": a.giver_id, "receiver_id": a.receiver_id, "text": a.text, "help_kind": a.help_kind,
         "context_kind": a.context_kind, "context_id": a.context_id, "link": a.link, "status": a.status,
         "visible": a.visible, "same_group": a.same_group, "reciprocal": a.reciprocal, "weight": a.weight,
         "giver_fields": a.giver_fields, "created_at": a.created_at.isoformat() if a.created_at else None,
         "accepted_at": a.accepted_at.isoformat() if a.accepted_at else None}
    if include_seal:
        d.update(seal_id=a.seal_id, sha256=a.sha256)
    return d


def _get(db: Session, assist_id: str) -> Assist:
    a = db.get(Assist, assist_id)
    if a is None:
        raise NotFound("assist not found")
    return a


def respond(db: Session, assist_id: str, user_id: str, accept: bool, visible: bool = True) -> dict[str, Any]:
    a = _get(db, assist_id)
    if a.receiver_id != user_id:
        raise NotFound("assist not found")
    if a.status != "pending":
        raise Conflict("already answered")
    a.status = "accepted" if accept else "declined"
    a.visible = bool(accept and visible)
    a.accepted_at = utcnow() if accept else None
    db.flush()
    payload = {"assist_id": a.id, "giver_id": a.giver_id, "receiver_id": a.receiver_id}
    if accept:  # reputation credits the receiver on this event, scaled by the anti-gaming weight
        events.publish(db, "assists.accepted", payload | {"weight": a.weight, "same_group": a.same_group,
                                                          "reciprocal": a.reciprocal})
    else:
        events.publish(db, "assists.declined", payload)
    return to_dict(a)


def set_visible(db: Session, assist_id: str, user_id: str, visible: bool) -> dict[str, Any]:
    a = _get(db, assist_id)
    if a.receiver_id != user_id:
        raise NotFound("assist not found")
    if a.status != "accepted":
        raise Conflict("accept the assist first")
    a.visible = visible
    db.flush()
    return to_dict(a)


def summary_for(db: Session, user_id: str) -> dict[str, Any]:
    rows = db.execute(select(Assist).where(Assist.receiver_id == user_id, Assist.status == "accepted",
                                           Assist.visible.is_(True)).order_by(Assist.created_at.desc())).scalars().all()
    by_kind = Counter(r.help_kind for r in rows)
    by_field: Counter[str] = Counter()
    for r in rows:
        for f in r.giver_fields or []:
            by_field[f] += 1
    return {"user_id": user_id, "count": len(rows), "weighted_count": round(sum(r.weight for r in rows), 2),
            "by_kind": dict(by_kind), "by_giver_field": dict(by_field),
            "same_group_count": sum(1 for r in rows if r.same_group),
            "flagged_reciprocal_count": sum(1 for r in rows if r.reciprocal),
            "recent": [to_dict(r, include_seal=False) for r in rows[:5]],
            "note": "Assists are thank-yous, not a score. No ranking exists."}


def verify(db: Session, assist_id: str) -> dict[str, Any]:
    a = _get(db, assist_id)
    hash_ok = hashlib.sha256(a.canonical.encode()).hexdigest() == a.sha256
    seal_ok: bool | None = None
    if a.seal_id:
        try:
            from agora.modules.seal import api as seal_api

            seal_ok = seal_api.verify_payload(db, a.seal_id, a.canonical.encode())
        except Exception:  # noqa: BLE001
            seal_ok = None
    return {"assist_id": a.id, "hash_ok": hash_ok, "seal_ok": seal_ok, "canonical": a.canonical, "sha256": a.sha256,
            "seal_id": a.seal_id, "ok": hash_ok and seal_ok is not False,
            "statement": "A seal shows this text existed unaltered by that time, signed by the giver's account. It is not legal proof of anything else."}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    rows = db.execute(select(Assist).where(or_(Assist.giver_id == user_id, Assist.receiver_id == user_id))).scalars().all()
    return {"assists_given": [to_dict(r) | {"canonical": r.canonical} for r in rows if r.giver_id == user_id],
            "assists_received": [to_dict(r) | {"canonical": r.canonical} for r in rows if r.receiver_id == user_id]}


def delete_user_data(db: Session, user_id: str) -> int:
    res = db.execute(delete(Assist).where(or_(Assist.giver_id == user_id, Assist.receiver_id == user_id)))
    return res.rowcount or 0
