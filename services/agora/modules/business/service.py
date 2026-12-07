"""Organisations, seats, briefs, the startup directory and plan requests."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.events import publish
from agora.core.models import User
from agora.core.notify import notify

from . import plans as P
from .models import BusinessBrief, BusinessOrg, BusinessPlanRequest, BusinessSeat

ADMIN_ROLES = ("owner", "admin")


def check_text(*texts: str) -> None:
    """Run text through moderation (lazy import; allowed if moderation is missing)."""
    try:
        from agora.modules.moderation import api as mod
    except Exception:  # noqa: BLE001 - module missing in a partial build
        return
    for t in texts:
        if t:
            ok, reasons = mod.check_text(t)
            if not ok:
                raise BadRequest("text not allowed: " + ", ".join(reasons))


def _slugify(db: Session, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "org"
    slug, n = base, 1
    while db.scalar(select(BusinessOrg.id).where(BusinessOrg.slug == slug)):
        n += 1
        slug = f"{base}-{n}"
    return slug


def _clean_list(values: list[str] | None, allowed: tuple[str, ...] | None = None, limit: int = 12) -> list[str]:
    out: list[str] = []
    for v in values or []:
        v = str(v).strip()[:60]
        if not v or v in out:
            continue
        if allowed is not None and v not in allowed:
            raise BadRequest(f"unknown value: {v}")
        out.append(v)
    return out[:limit]


# ---------- orgs ----------

def get_org(db: Session, org_id_or_slug: str, *, active_only: bool = True) -> BusinessOrg:
    org = db.get(BusinessOrg, org_id_or_slug) or db.scalar(select(BusinessOrg).where(BusinessOrg.slug == org_id_or_slug))
    if org is None or (active_only and org.status != "active"):
        raise NotFound("organisation not found")
    return org


def seat_of(db: Session, org_id: str, user_id: str) -> BusinessSeat | None:
    return db.scalar(select(BusinessSeat).where(BusinessSeat.org_id == org_id, BusinessSeat.user_id == user_id,
                                                BusinessSeat.accepted.is_(True)))


def require_seat(db: Session, org_id: str, user_id: str, admin: bool = False) -> BusinessSeat:
    seat = seat_of(db, org_id, user_id)
    if seat is None or (admin and seat.role not in ADMIN_ROLES):
        raise Forbidden("you do not hold a seat with that role in this organisation")
    return seat


def create_org(db: Session, user_id: str, data: dict[str, Any]) -> BusinessOrg:
    kind = data.get("kind", "startup")
    if kind not in P.KINDS:
        raise BadRequest("kind must be startup or business")
    if data.get("stage", "idea") not in P.STAGES:
        raise BadRequest("unknown stage")
    owned = db.scalar(select(func.count()).select_from(BusinessSeat).where(
        BusinessSeat.user_id == user_id, BusinessSeat.role == "owner"))
    if owned >= 3:
        raise Conflict("you already own 3 organisations")
    check_text(data["name"], data.get("tagline", ""), data.get("about", ""))
    org = BusinessOrg(
        slug=_slugify(db, data["name"]), name=data["name"].strip(), kind=kind, tagline=data.get("tagline", ""),
        about=data.get("about", ""), website=data.get("website", ""), location=data.get("location", ""),
        fields=_clean_list(data.get("fields")), stage=data.get("stage", "idea"), team_size=data.get("team_size", 1),
        founded_year=data.get("founded_year"), looking_for=_clean_list(data.get("looking_for"), P.CATEGORIES),
        plan=P.DEFAULT_PLAN[kind], created_by=user_id,
    )
    db.add(org)
    db.flush()
    db.add(BusinessSeat(org_id=org.id, user_id=user_id, role="owner", accepted=True))
    db.flush()
    publish(db, "business.org_created", {"org_id": org.id, "kind": kind})
    return org


EDITABLE = ("name", "tagline", "about", "website", "location", "fields", "stage", "team_size", "founded_year", "looking_for")


def update_org(db: Session, org_id: str, user_id: str, data: dict[str, Any]) -> BusinessOrg:
    org = get_org(db, org_id)
    require_seat(db, org.id, user_id, admin=True)
    check_text(data.get("name") or "", data.get("tagline") or "", data.get("about") or "")
    for key in EDITABLE:
        if data.get(key) is None:
            continue
        val = data[key]
        if key == "fields":
            val = _clean_list(val)
        elif key == "looking_for":
            val = _clean_list(val, P.CATEGORIES)
        elif key == "stage" and val not in P.STAGES:
            raise BadRequest("unknown stage")
        setattr(org, key, val)
    db.flush()
    return org


def org_view(db: Session, org: BusinessOrg, viewer_id: str | None = None) -> dict[str, Any]:
    """Public page data. Never lists who holds seats (staff choose to show themselves in chat, not here)."""
    p = P.plan(org.plan)
    out: dict[str, Any] = {
        "id": org.id, "slug": org.slug, "name": org.name, "kind": org.kind, "tagline": org.tagline, "about": org.about,
        "website": org.website, "location": org.location, "fields": org.fields, "stage": org.stage,
        "team_size": org.team_size, "founded_year": org.founded_year, "looking_for": org.looking_for,
        "verified": org.verified and p["verified_badge"], "plan_label": p["label"],
        "open_briefs": [brief_view(b) for b in open_briefs(db, org.id)],
    }
    if viewer_id is not None:
        seat = seat_of(db, org.id, viewer_id)
        out["my_role"] = seat.role if seat else None
    return out


def directory(db: Session, kind: str | None = None, field: str | None = None, looking_for: str | None = None,
              q: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(BusinessOrg).where(BusinessOrg.status == "active").order_by(BusinessOrg.verified.desc(),
                                                                               BusinessOrg.created_at.desc())
    if kind:
        stmt = stmt.where(BusinessOrg.kind == kind)
    rows = db.scalars(stmt).all()
    out = []
    for org in rows:
        if field and field.lower() not in [f.lower() for f in org.fields]:
            continue
        if looking_for and looking_for not in org.looking_for:
            continue
        if q and q.lower() not in f"{org.name} {org.tagline} {' '.join(org.fields)}".lower():
            continue
        out.append({"slug": org.slug, "name": org.name, "kind": org.kind, "tagline": org.tagline, "fields": org.fields,
                    "stage": org.stage, "looking_for": org.looking_for, "location": org.location,
                    "verified": org.verified and P.plan(org.plan)["verified_badge"],
                    "open_briefs": len(open_briefs(db, org.id))})
        if len(out) >= limit:
            break
    return out


def my_orgs(db: Session, user_id: str) -> list[dict[str, Any]]:
    seats = db.scalars(select(BusinessSeat).where(BusinessSeat.user_id == user_id)).all()
    out = []
    for s in seats:
        org = db.get(BusinessOrg, s.org_id)
        if org is not None:
            out.append({"seat_id": s.id, "role": s.role, "accepted": s.accepted, "slug": org.slug, "name": org.name,
                        "kind": org.kind, "plan": org.plan, "status": org.status})
    return out


# ---------- seats ----------

def invite_seat(db: Session, org_id: str, by: str, user_id: str, role: str = "member") -> BusinessSeat:
    org = get_org(db, org_id)
    require_seat(db, org.id, by, admin=True)
    if role not in ("admin", "member"):
        raise BadRequest("role must be admin or member")
    user = db.get(User, user_id)
    if user is None or user.is_agent or user.status != "active":
        raise BadRequest("seats are for active human members")
    if db.scalar(select(BusinessSeat.id).where(BusinessSeat.org_id == org.id, BusinessSeat.user_id == user_id)):
        raise Conflict("already invited")
    used = db.scalar(select(func.count()).select_from(BusinessSeat).where(BusinessSeat.org_id == org.id))
    if used >= P.plan(org.plan)["seats"]:
        raise Conflict("seat limit for this plan reached")
    seat = BusinessSeat(org_id=org.id, user_id=user_id, role=role)
    db.add(seat)
    db.flush()
    notify(db, user_id, "business.seat_invite", f"{org.name} invited you to a seat",
           "Accept or decline on the Business page.", {"seat_id": seat.id, "org": org.slug})
    return seat


def answer_seat(db: Session, seat_id: str, user_id: str, accept: bool) -> dict[str, Any]:
    seat = db.get(BusinessSeat, seat_id)
    if seat is None or seat.user_id != user_id:
        raise NotFound("invite not found")
    if accept:
        seat.accepted = True
        db.flush()
        return {"seat_id": seat.id, "accepted": True}
    if seat.role == "owner":
        raise BadRequest("owners transfer ownership before leaving")
    db.delete(seat)
    db.flush()
    return {"seat_id": seat_id, "accepted": False}


# ---------- briefs ----------

def open_briefs(db: Session, org_id: str) -> list[BusinessBrief]:
    return list(db.scalars(select(BusinessBrief).where(BusinessBrief.org_id == org_id, BusinessBrief.status == "open")
                           .order_by(BusinessBrief.created_at.desc())).all())


def brief_view(b: BusinessBrief) -> dict[str, Any]:
    return {"id": b.id, "org_id": b.org_id, "category": b.category, "title": b.title, "body": b.body,
            "fields": b.fields, "compensation": b.compensation, "remote": b.remote, "status": b.status,
            "created_at": b.created_at.isoformat() if b.created_at else None}


def create_brief(db: Session, org_id: str, user_id: str, data: dict[str, Any]) -> BusinessBrief:
    org = get_org(db, org_id)
    require_seat(db, org.id, user_id)
    if data["category"] not in P.CATEGORIES:
        raise BadRequest("unknown category")
    if len(open_briefs(db, org.id)) >= P.plan(org.plan)["open_briefs"]:
        raise Conflict("open brief limit for this plan reached; close one or change plan")
    check_text(data["title"], data["body"], data.get("compensation", ""))
    b = BusinessBrief(org_id=org.id, created_by=user_id, category=data["category"], title=data["title"],
                      body=data["body"], fields=_clean_list(data.get("fields")),
                      compensation=data.get("compensation", ""), remote=data.get("remote", True))
    db.add(b)
    db.flush()
    publish(db, "business.brief_opened", {"brief_id": b.id, "org_id": org.id, "category": b.category})
    return b


def close_brief(db: Session, brief_id: str, user_id: str) -> BusinessBrief:
    b = db.get(BusinessBrief, brief_id)
    if b is None:
        raise NotFound("brief not found")
    require_seat(db, b.org_id, user_id)
    b.status = "closed"
    db.flush()
    return b


# ---------- plans ----------

def request_plan(db: Session, org_id: str, user_id: str, plan: str, cycle: str) -> BusinessPlanRequest:
    org = get_org(db, org_id)
    require_seat(db, org.id, user_id, admin=True)
    if plan not in P.PLANS or org.kind not in P.plan(plan)["kinds"]:
        raise BadRequest("that plan is not available for this kind of organisation")
    if cycle not in ("monthly", "annual"):
        raise BadRequest("cycle must be monthly or annual")
    req = BusinessPlanRequest(org_id=org.id, requested_by=user_id, plan=plan, billing_cycle=cycle)
    db.add(req)
    db.flush()
    publish(db, "business.plan_requested", {"org_id": org.id, "plan": plan, "cycle": cycle})
    return req


def set_plan(db: Session, org_id: str, plan: str) -> BusinessOrg:
    org = get_org(db, org_id, active_only=False)
    if plan not in P.PLANS or org.kind not in P.plan(plan)["kinds"]:
        raise BadRequest("that plan is not available for this kind of organisation")
    org.plan = plan
    for req in db.scalars(select(BusinessPlanRequest).where(BusinessPlanRequest.org_id == org.id,
                                                            BusinessPlanRequest.status == "pending")):
        req.status = "approved" if req.plan == plan else "rejected"
    db.flush()
    return org


def set_status(db: Session, org_id: str, *, verified: bool | None = None, status: str | None = None) -> BusinessOrg:
    org = get_org(db, org_id, active_only=False)
    if verified is not None:
        org.verified = verified
    if status is not None:
        if status not in ("active", "suspended"):
            raise BadRequest("status must be active or suspended")
        org.status = status
    db.flush()
    return org


def month_start() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
