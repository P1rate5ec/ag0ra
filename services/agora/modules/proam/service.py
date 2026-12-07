"""Pro-Am Bridge logic."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import rules
from .models import PAClaim, PACredit, PAProfile, PARequest, PASubmission

log = logging.getLogger("agora.proam")


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return bool(mod.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001
        return False


# --- profiles ---------------------------------------------------------------------------------------------
def upsert_profile(db: Session, user_id: str, data: dict) -> PAProfile:
    if (p := rules.region_problem(data.get("region", ""))):
        raise BadRequest(p)
    eq = data.get("equipment")
    if eq is not None:
        for e in eq:
            if e.get("kind") not in rules.EQUIPMENT_KINDS:
                raise BadRequest(f"equipment kind must be one of {rules.EQUIPMENT_KINDS}")
    prof = db.execute(select(PAProfile).where(PAProfile.user_id == user_id)).scalar_one_or_none() or PAProfile(user_id=user_id)
    for k, v in data.items():
        setattr(prof, k, v)
    db.add(prof)
    db.flush()
    return prof


def profile_of(db: Session, user_id: str) -> PAProfile | None:
    return db.execute(select(PAProfile).where(PAProfile.user_id == user_id)).scalar_one_or_none()


def profile_view(db: Session, prof: PAProfile, with_record: bool = True) -> dict:
    d = {"user_id": prof.user_id, "skills": prof.skills, "equipment": prof.equipment, "region": prof.region, "bio": prof.bio,
         "tier": prof.tier, "accepted_count": prof.accepted_count}
    if with_record:
        d["record"] = [{"title": c.title, "credit_type": c.credit_type, "at": c.created_at.isoformat()}
                       for c in db.execute(select(PACredit).where(PACredit.user_id == prof.user_id).order_by(PACredit.created_at.desc()).limit(50)).scalars()]
    return d


# --- requests ---------------------------------------------------------------------------------------------
def create_request(db: Session, requester_id: str, data: dict) -> PARequest:
    if data["kind"] not in rules.REQUEST_KINDS:
        raise BadRequest(f"kind must be one of {rules.REQUEST_KINDS}")
    if data["credit_type"] not in rules.CREDIT_TYPES:
        raise BadRequest(f"credit_type must be one of {rules.CREDIT_TYPES}")
    if data["credit_type"] == "paid" and not data.get("pay_amount_minor"):
        raise BadRequest("a paid request needs pay_amount_minor")
    if data["credit_type"] == "co_authorship" and not data.get("credit_group_id"):
        raise BadRequest("co_authorship credit needs credit_group_id (your group, where the ledger entry is logged)")
    if data.get("credit_group_id"):
        groups.require_member(db, data["credit_group_id"], requester_id)
    bad = [e for e in data.get("required_equipment", []) if e not in rules.EQUIPMENT_KINDS]
    if bad:
        raise BadRequest(f"unknown equipment kind: {bad[0]}")
    if (p := rules.region_problem(data.get("region", ""))):
        raise BadRequest(p)
    if not data.get("data_format", {}).get("fields"):
        raise BadRequest("data_format.fields is required (the exact metadata to return)")
    r = PARequest(requester_id=requester_id, **data)
    text = f"{r.title} {r.specs} {r.safety_notes}"
    r.review_reasons = rules.check_request(text, r.declared_hazards, r.declared_human_subjects, r.declared_protected_species)
    r.status = "pending_review" if r.review_reasons else "open"
    db.add(r)
    db.flush()
    if r.status == "pending_review":
        _report(db, r)
    events.publish(db, "proam.request_created", {"request_id": r.id, "status": r.status})
    return r


def _report(db: Session, r: PARequest) -> None:
    try:
        from agora.modules.moderation import api as mod

        mod.report(db, r.requester_id, "proam_request", r.id, "proam:" + ",".join(r.review_reasons), r.title[:200])
    except Exception:  # noqa: BLE001
        log.info("moderation report unavailable; request %s is in the proam review queue", r.id)


def review(db: Session, r: PARequest, moderator_id: str, approve: bool, note: str) -> PARequest:
    if r.status != "pending_review":
        raise Conflict("not awaiting review")
    r.status, r.review_note, r.reviewed_by = ("open" if approve else "blocked"), note[:500], moderator_id
    db.flush()
    notify(db, r.requester_id, "proam.review", "Your request was " + ("approved" if approve else "not approved"), note[:200], {"request_id": r.id})
    return r


def get_request(db: Session, rid: str) -> PARequest:
    r = db.get(PARequest, rid)
    if r is None:
        raise NotFound("request not found")
    return r


def visible_request(db: Session, rid: str, user_id: str) -> PARequest:
    r = get_request(db, rid)
    if r.requester_id != user_id and (r.status != "open" or _blocked(db, r.requester_id, user_id)):
        raise NotFound("request not found")
    return r


def request_view(r: PARequest, owner: bool = False) -> dict:
    d = {"id": r.id, "title": r.title, "kind": r.kind, "specs": r.specs, "data_format": r.data_format, "status": r.status,
         "deadline": r.deadline.isoformat() if r.deadline else None, "region": r.region, "required_equipment": r.required_equipment,
         "required_skills": r.required_skills, "credit_type": r.credit_type, "safety_notes": r.safety_notes,
         "requester_id": r.requester_id, "pay_amount_minor": r.pay_amount_minor, "currency": r.currency}
    if owner:
        d["review_reasons"], d["review_note"] = r.review_reasons, r.review_note
    return d


def score(prof: PAProfile, r: PARequest) -> float:
    kinds = {e.get("kind") for e in prof.equipment}
    need = set(r.required_equipment)
    if need and not (need & kinds):
        return 0.0
    s = 3.0 * (len(need & kinds) / len(need) if need else 0.5)
    skills = {x.lower() for x in prof.skills}
    rs = {x.lower() for x in r.required_skills}
    s += 2.0 * (len(rs & skills) / len(rs)) if rs else 0.5
    if r.region and prof.region:
        a, b = r.region.upper(), prof.region.upper()
        s += 1.5 if a == b else 0.75 if a.split("-")[0] == b.split("-")[0] else 0.0
    return round(s + {"newcomer": 0, "contributor": 0.1, "regular": 0.2, "trusted": 0.3}[prof.tier], 3)


def matches(db: Session, r: PARequest, limit: int = 20) -> list[dict]:
    out = []
    for prof in db.execute(select(PAProfile).where(PAProfile.visible.is_(True))).scalars():
        if prof.user_id == r.requester_id or _blocked(db, r.requester_id, prof.user_id):
            continue
        sc = score(prof, r)
        if sc > 0:
            out.append({"user_id": prof.user_id, "score": sc, "tier": prof.tier, "equipment": [e.get("kind") for e in prof.equipment],
                        "region": prof.region})
    return sorted(out, key=lambda x: -x["score"])[:limit]


def open_for(db: Session, user_id: str) -> list[dict]:
    prof = profile_of(db, user_id)
    rows = db.execute(select(PARequest).where(PARequest.status == "open").order_by(PARequest.created_at.desc()).limit(200)).scalars()
    out = []
    for r in rows:
        if r.requester_id == user_id or _blocked(db, r.requester_id, user_id):
            continue
        out.append({**request_view(r), "match_score": score(prof, r) if prof else None})
    return sorted(out, key=lambda x: -(x["match_score"] or 0))


# --- claims -----------------------------------------------------------------------------------------------
def claim(db: Session, r: PARequest, user_id: str, note: str) -> PAClaim:
    if r.requester_id == user_id:
        raise BadRequest("you cannot take your own request")
    if r.status != "open":
        raise Conflict("request is not open")
    if _blocked(db, r.requester_id, user_id):
        raise Forbidden("not available")
    if profile_of(db, user_id) is None:
        raise BadRequest("create a hobbyist profile first")
    if db.execute(select(PAClaim).where(PAClaim.request_id == r.id, PAClaim.user_id == user_id,
                                        PAClaim.status.in_(["pending", "assigned", "accepted"]))).first():
        raise Conflict("you already took this request")
    live = db.execute(select(PAClaim).where(PAClaim.request_id == r.id, PAClaim.status.in_(["pending", "assigned"]))).scalars().all()
    if len(live) >= r.max_takers:
        raise Conflict("this request has enough takers")
    c = PAClaim(request_id=r.id, user_id=user_id, note=note)
    db.add(c)
    db.flush()
    notify(db, r.requester_id, "proam.claim", "A hobbyist offered to help", r.title[:200], {"request_id": r.id, "claim_id": c.id})
    return c


def get_claim(db: Session, cid: str) -> tuple[PAClaim, PARequest]:
    c = db.get(PAClaim, cid)
    if c is None:
        raise NotFound("claim not found")
    return c, get_request(db, c.request_id)


def assign(db: Session, c: PAClaim, r: PARequest, user_id: str, accept: bool) -> PAClaim:
    if r.requester_id != user_id:
        raise NotFound("claim not found")
    if c.status != "pending":
        raise Conflict("claim already handled")
    c.status = "assigned" if accept else "declined"
    if accept and r.credit_type == "paid" and r.pay_amount_minor:
        try:
            from agora.modules.escrow import api as escrow

            deal = escrow.create_deal(db, r.requester_id, c.user_id, f"Pro-Am: {r.title}"[:200],
                                      [{"amount_minor": r.pay_amount_minor, "description": "Deliver the requested data",
                                        "condition": "both_sign_off"}], buyer_id=r.requester_id, currency=r.currency)
            c.escrow_deal_id = deal["id"]
        except Exception as exc:  # noqa: BLE001
            log.info("escrow deal not created: %s", getattr(exc, "detail", type(exc).__name__))
    db.flush()
    notify(db, c.user_id, "proam.assigned" if accept else "proam.declined", "Your offer was " + ("accepted" if accept else "declined"),
           r.title[:200], {"request_id": r.id, "claim_id": c.id})
    return c


def withdraw(db: Session, c: PAClaim, user_id: str) -> PAClaim:
    if c.user_id != user_id:
        raise NotFound("claim not found")
    if c.status not in ("pending", "assigned"):
        raise Conflict("cannot withdraw now")
    c.status = "withdrawn"
    db.flush()
    return c


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def submit(db: Session, c: PAClaim, r: PARequest, user_id: str, meta: dict[str, Any], notes: str, links: list[str]) -> PASubmission:
    if c.user_id != user_id:
        raise NotFound("claim not found")
    if c.status != "assigned":
        raise Conflict("the requester has not assigned this to you")
    if r.deadline and utcnow() > _aware(r.deadline):  # type: ignore[operator]
        raise Conflict("deadline passed")
    if db.execute(select(PASubmission).where(PASubmission.claim_id == c.id, PASubmission.status == "submitted")).first():
        raise Conflict("a submission is awaiting review")
    errs = rules.check_metadata(r.data_format, meta)
    if errs:
        raise BadRequest("invalid metadata: " + "; ".join(errs))
    if any(not (u.startswith("https://") and len(u) < 500) for u in links):
        raise BadRequest("links must be https URLs")
    s = PASubmission(claim_id=c.id, request_id=r.id, user_id=user_id, metadata_=meta, notes=notes, links=links)
    db.add(s)
    prof = profile_of(db, user_id)
    if prof:
        prof.submitted_count += 1
    db.flush()
    notify(db, r.requester_id, "proam.submission", "A hobbyist submitted data", r.title[:200], {"request_id": r.id, "submission_id": s.id})
    return s


def decide(db: Session, s: PASubmission, user_id: str, accept: bool, note: str) -> PASubmission:
    r = get_request(db, s.request_id)
    if r.requester_id != user_id:
        raise NotFound("submission not found")
    if s.status != "submitted":
        raise Conflict("already decided")
    s.status, s.review_note = ("accepted" if accept else "rejected"), note[:500]
    if accept:
        c = db.get(PAClaim, s.claim_id)
        if c:
            c.status = "accepted"
        prof = profile_of(db, s.user_id)
        if prof:
            prof.accepted_count += 1
            prof.tier = rules.tier_for(prof.accepted_count)
        _credit(db, r, s)
        events.publish(db, "proam.accepted", {"request_id": r.id, "user_id": s.user_id})
    db.flush()
    notify(db, s.user_id, "proam.decision", "Your submission was " + ("accepted" if accept else "not accepted"), note[:200],
           {"request_id": r.id, "submission_id": s.id})
    return s


def _credit(db: Session, r: PARequest, s: PASubmission) -> None:
    logged, note = False, ""
    if r.credit_type == "co_authorship" and r.credit_group_id:
        try:
            from agora.modules.ledger import api as ledger

            ledger.log_contribution(db, r.credit_group_id, r.id, s.user_id, "data", f"Pro-Am contribution to '{r.title}'",
                                    hashes=None)
            logged = True
        except Exception as exc:  # noqa: BLE001 - ledger only logs members of the group
            note = f"ledger entry not logged ({getattr(exc, 'detail', type(exc).__name__)}); add them to the group or record by hand"[:300]
    elif r.credit_type == "assists":
        try:
            from agora.modules.assists import api as assists

            assists.give(db, r.requester_id, s.user_id, f"Gathered data for '{r.title}'"[:500], "proam_request", r.id)
            logged = True
        except Exception as exc:  # noqa: BLE001
            note = f"assist not created ({getattr(exc, 'detail', type(exc).__name__)})"[:300]
    elif r.credit_type == "paid":
        note = "payment is settled through the escrow deal"
    db.add(PACredit(user_id=s.user_id, request_id=r.id, title=r.title, credit_type=r.credit_type, ledger_logged=logged, note=note))


def my_claims(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(PAClaim).where(PAClaim.user_id == user_id).order_by(PAClaim.created_at.desc())).scalars()
    return [{"id": c.id, "request_id": c.request_id, "status": c.status, "escrow_deal_id": c.escrow_deal_id} for c in rows]


def export_for(db: Session, user_id: str) -> dict:
    prof = profile_of(db, user_id)
    reqs = db.execute(select(PARequest).where(PARequest.requester_id == user_id)).scalars().all()
    subs = db.execute(select(PASubmission).where(PASubmission.user_id == user_id)).scalars().all()
    return {"profile": profile_view(db, prof) if prof else None, "requests": [request_view(r, True) for r in reqs],
            "claims": my_claims(db, user_id),
            "submissions": [{"id": s.id, "request_id": s.request_id, "metadata": s.metadata_, "notes": s.notes, "status": s.status} for s in subs],
            "credits": [{"title": c.title, "credit_type": c.credit_type, "note": c.note} for c in
                        db.execute(select(PACredit).where(PACredit.user_id == user_id)).scalars()]}


def delete_for(db: Session, user_id: str) -> None:
    prof = profile_of(db, user_id)
    if prof:
        db.delete(prof)
    for c in db.execute(select(PAClaim).where(PAClaim.user_id == user_id)).scalars():
        if c.status in ("pending", "assigned"):
            c.status = "withdrawn"
        c.user_id, c.note = "deleted", ""
    for s in db.execute(select(PASubmission).where(PASubmission.user_id == user_id)).scalars():
        s.user_id, s.notes, s.links = "deleted", "", []
    for cr in db.execute(select(PACredit).where(PACredit.user_id == user_id)).scalars():
        db.delete(cr)
    for r in db.execute(select(PARequest).where(PARequest.requester_id == user_id)).scalars():
        r.status, r.requester_id = "closed", "deleted"
    db.flush()
