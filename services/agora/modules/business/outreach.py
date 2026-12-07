"""How organisations and members meet, with the member always in control.

1. Members browse briefs (ranked on THEIR side by their own fields; the org never learns who looked).
2. A member raises a hand on a brief. The org sees the pen name, badges and the member's note.
3. An org on a paid plan may send an intro request, but only to a member who opted in to that category.
   Refusals look identical whether the member never opted in, paused, or blocked the org, so opt-in status
   cannot be probed. Quota per calendar month. Every intro names the org and offers one-tap "stop all".
Contact details are never shared. On accept, a direct chat opens and that is the only channel.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.events import publish
from agora.core.models import User
from agora.core.notify import notify

from . import plans as P
from . import service as S
from .models import BusinessBrief, BusinessInterest, BusinessIntro, BusinessOptIn, BusinessOrg

NOT_AVAILABLE = "this member is not taking intro requests for that"


def persona(db: Session, user_id: str) -> dict[str, Any]:
    """Pen name and badges only. Falls back to a neutral label, never the real name."""
    try:
        from agora.modules.profile import api as profile_api
        p = profile_api.persona_for(db, user_id) or {}
    except Exception:  # noqa: BLE001 - profile module missing
        p = {}
    return {"pen_name": p.get("pen_name") or "Agora member", "badges": list(p.get("badges") or [])}


def _member_fields(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.matching import api as matching_api
        fields = set(matching_api.fields_of(db, user_id))
        if fields:
            return {f.lower() for f in fields}
    except Exception:  # noqa: BLE001, S110 - matching missing; fall back to the profile
        pass
    try:
        from agora.modules.profile import api as profile_api
        prof = profile_api.get_profile(db, user_id) or {}
        return {str(f).lower() for f in (prof.get("fields") or []) + (prof.get("topics") or [])}
    except Exception:  # noqa: BLE001
        return set()


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod
        return mod.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001
        return False


def _open_dm(db: Session, user_ids: list[str], first: str) -> str | None:
    zids = [u.zulip_user_id for u in (db.get(User, i) for i in user_ids) if u is not None and u.zulip_user_id]
    if len(zids) < 2:
        return None
    try:
        return get_chat_bridge().open_dm(zids, first)
    except Exception:  # noqa: BLE001 - chat engine down; the accept still stands
        return None


# ---------- member side ----------

def get_optin(db: Session, user_id: str) -> dict[str, Any]:
    row = db.scalar(select(BusinessOptIn).where(BusinessOptIn.user_id == user_id))
    return {"categories": list(row.categories) if row else [], "paused": bool(row.paused) if row else False}


def set_optin(db: Session, user_id: str, categories: list[str], paused: bool = False) -> dict[str, Any]:
    cats = S._clean_list(categories, P.CATEGORIES)
    row = db.scalar(select(BusinessOptIn).where(BusinessOptIn.user_id == user_id))
    if row is None:
        row = BusinessOptIn(user_id=user_id)
        db.add(row)
    row.categories, row.paused = cats, paused
    db.flush()
    return get_optin(db, user_id)


def stop_all(db: Session, user_id: str) -> dict[str, Any]:
    """The one-tap unsubscribe shown on every intro."""
    return set_optin(db, user_id, [], paused=True)


def briefs_for_me(db: Session, user_id: str, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    mine = _member_fields(db, user_id)
    stmt = select(BusinessBrief, BusinessOrg).join(BusinessOrg, BusinessOrg.id == BusinessBrief.org_id).where(
        BusinessBrief.status == "open", BusinessOrg.status == "active")
    if category:
        stmt = stmt.where(BusinessBrief.category == category)
    scored = []
    for b, org in db.execute(stmt).all():
        overlap = len(mine & {f.lower() for f in b.fields})
        scored.append((overlap, b.created_at or datetime.min.replace(tzinfo=UTC), b, org))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    out = []
    for overlap, _, b, org in scored[:limit]:
        out.append({**S.brief_view(b), "org": {"slug": org.slug, "name": org.name, "kind": org.kind,
                                               "verified": org.verified and P.plan(org.plan)["verified_badge"]},
                    "matches_my_fields": overlap > 0})
    return out


def raise_hand(db: Session, brief_id: str, user_id: str, note: str) -> BusinessInterest:
    b = db.get(BusinessBrief, brief_id)
    if b is None or b.status != "open":
        raise NotFound("brief not found or closed")
    if S.seat_of(db, b.org_id, user_id):
        raise BadRequest("you hold a seat in this organisation")
    if db.scalar(select(BusinessInterest.id).where(BusinessInterest.brief_id == b.id,
                                                   BusinessInterest.user_id == user_id)):
        raise Conflict("you already raised your hand on this brief")
    S.check_text(note)
    row = BusinessInterest(brief_id=b.id, org_id=b.org_id, user_id=user_id, note=note)
    db.add(row)
    db.flush()
    publish(db, "business.hand_raised", {"brief_id": b.id, "org_id": b.org_id})  # no user id in the event
    return row


def withdraw_hand(db: Session, interest_id: str, user_id: str) -> None:
    row = db.get(BusinessInterest, interest_id)
    if row is None or row.user_id != user_id:
        raise NotFound("not found")
    row.status, row.note = "withdrawn", ""
    db.flush()


def my_activity(db: Session, user_id: str) -> dict[str, Any]:
    hands = db.scalars(select(BusinessInterest).where(BusinessInterest.user_id == user_id,
                                                      BusinessInterest.status != "withdrawn")).all()
    intros = db.scalars(select(BusinessIntro).where(BusinessIntro.user_id == user_id)
                        .order_by(BusinessIntro.created_at.desc())).all()

    def org_name(oid: str) -> str:
        o = db.get(BusinessOrg, oid)
        return o.name if o else "(removed)"
    return {
        "hands": [{"id": h.id, "brief_id": h.brief_id, "org": org_name(h.org_id), "status": h.status} for h in hands],
        "intros": [{"id": i.id, "org": org_name(i.org_id), "category": i.category, "message": i.message,
                    "status": i.status, "conversation_id": i.conversation_id} for i in intros],
        "optin": get_optin(db, user_id),
    }


def answer_intro(db: Session, intro_id: str, user_id: str, accept: bool) -> BusinessIntro:
    row = db.get(BusinessIntro, intro_id)
    if row is None or row.user_id != user_id:
        raise NotFound("intro not found")
    if row.status != "pending":
        raise Conflict("already answered")
    row.status = "accepted" if accept else "declined"
    row.responded_at = datetime.now(UTC)
    if accept:
        org = db.get(BusinessOrg, row.org_id)
        row.conversation_id = _open_dm(db, [user_id, row.sender_id],
                                       f"Intro accepted: {org.name if org else 'organisation'} and "
                                       f"{persona(db, user_id)['pen_name']}. Contact details stay private.")
        notify(db, row.sender_id, "business.intro_accepted", "Intro accepted", "A direct chat is open.",
               {"intro_id": row.id})
    db.flush()
    return row


# ---------- org side ----------

def interests_for_org(db: Session, org_id: str, user_id: str, brief_id: str | None = None) -> list[dict[str, Any]]:
    org = S.get_org(db, org_id)
    S.require_seat(db, org.id, user_id)
    stmt = select(BusinessInterest).where(BusinessInterest.org_id == org.id, BusinessInterest.status != "withdrawn")
    if brief_id:
        stmt = stmt.where(BusinessInterest.brief_id == brief_id)
    return [{"id": r.id, "brief_id": r.brief_id, "note": r.note, "status": r.status,
             "conversation_id": r.conversation_id, "member": persona(db, r.user_id)}
            for r in db.scalars(stmt.order_by(BusinessInterest.created_at)).all()]


def answer_interest(db: Session, interest_id: str, user_id: str, accept: bool) -> BusinessInterest:
    row = db.get(BusinessInterest, interest_id)
    if row is None or row.status == "withdrawn":
        raise NotFound("not found")
    S.require_seat(db, row.org_id, user_id)
    if row.status != "pending":
        raise Conflict("already answered")
    row.status = "accepted" if accept else "declined"
    if accept:
        row.conversation_id = _open_dm(db, [row.user_id, user_id], "Your raised hand was accepted. Say hello.")
    org = db.get(BusinessOrg, row.org_id)
    notify(db, row.user_id, f"business.hand_{row.status}", f"{org.name if org else 'An organisation'} "
           f"{'accepted' if accept else 'declined'} your raised hand", "", {"interest_id": row.id})
    db.flush()
    return row


def intros_used(db: Session, org_id: str) -> int:
    return db.scalar(select(func.count()).select_from(BusinessIntro).where(
        BusinessIntro.org_id == org_id, BusinessIntro.created_at >= S.month_start())) or 0


def send_intro(db: Session, org_id: str, sender_id: str, user_id: str, category: str, message: str) -> BusinessIntro:
    org = S.get_org(db, org_id)
    S.require_seat(db, org.id, sender_id)
    if category not in P.CATEGORIES:
        raise BadRequest("unknown category")
    quota = P.plan(org.plan)["contacts_per_month"]
    if quota == 0:
        raise Forbidden("intro requests need a paid plan; members can still raise their hand on your briefs")
    if intros_used(db, org.id) >= quota:
        raise Conflict("monthly intro quota reached")
    target = db.get(User, user_id)
    optin = db.scalar(select(BusinessOptIn).where(BusinessOptIn.user_id == user_id))
    if (target is None or target.is_agent or target.status != "active" or optin is None or optin.paused
            or category not in optin.categories or _blocked(db, sender_id, user_id) or S.seat_of(db, org.id, user_id)):
        raise Forbidden(NOT_AVAILABLE)
    if db.scalar(select(BusinessIntro.id).where(BusinessIntro.org_id == org.id, BusinessIntro.user_id == user_id,
                                                BusinessIntro.status == "pending")):
        raise Conflict("an intro to this member is already pending")
    S.check_text(message)
    row = BusinessIntro(org_id=org.id, sender_id=sender_id, user_id=user_id, category=category, message=message)
    db.add(row)
    db.flush()
    notify(db, user_id, "business.intro", f"Intro request from {org.name} ({category.replace('_', ' ')})",
           message[:280] + f"\n\nSent by {org.name}{' (verified)' if org.verified else ''} through Agora. "
           "Stop all business intros any time in Settings > Business.", {"intro_id": row.id, "org": org.slug, "stop_all": "/v1/business/me/stop-all"})
    return row
