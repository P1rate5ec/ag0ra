from __future__ import annotations

import contextlib
import hashlib
import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember
from agora.core.notify import notify

from .models import PMCheckin, PMFeedback, PMInvite, PMOptIn, PMPilot

NOT_ADVICE = "Pilot terms are an agreement between the maker and the lab. This is not legal advice."


def _check(text: str) -> None:
    with contextlib.suppress(Exception):
        from agora.modules.moderation import api as mod

        ok, reasons = mod.check_text(text)
        if not ok:
            raise BadRequest(f"text not allowed: {', '.join(reasons)}")


def create_pilot(db: Session, maker_id: str, data: dict[str, Any]) -> PMPilot:
    _check(" ".join(str(data.get(k, "")) for k in ("title", "tool_description", "requirements")))
    n = int(data.get("target_labs") or 5)
    if not 1 <= n <= 20:
        raise BadRequest("target_labs must be 1..20")
    offers = data.get("offers") or {}
    if int(offers.get("payment_minor", 0) or 0) < 0:
        raise BadRequest("payment must not be negative")
    p = PMPilot(maker_id=maker_id, **{k: data.get(k) for k in (
        "title", "tool_description", "field", "method", "requirements", "time_needed", "offers", "data_terms",
        "window_start", "window_end") if data.get(k) is not None}, target_labs=n)
    db.add(p)
    db.flush()
    return p


def get_pilot(db: Session, pilot_id: str) -> PMPilot:
    p = db.get(PMPilot, pilot_id)
    if p is None:
        raise NotFound("pilot not found")
    return p


def own_pilot(db: Session, pilot_id: str, user_id: str) -> PMPilot:
    p = get_pilot(db, pilot_id)
    if p.maker_id != user_id:
        raise NotFound("pilot not found")
    return p


def set_optin(db: Session, user_id: str, group_id: str, enabled: bool, cap: int) -> PMOptIn:
    groups.require_group_admin(db, group_id, user_id)
    if not 0 <= cap <= 10:
        raise BadRequest("monthly_cap must be 0..10")
    row = db.execute(select(PMOptIn).where(PMOptIn.group_id == group_id)).scalar_one_or_none()
    if row is None:
        row = PMOptIn(group_id=group_id, set_by=user_id)
        db.add(row)
    row.enabled, row.monthly_cap, row.set_by = enabled, cap, user_id
    db.flush()
    return row


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", s.lower())}


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _used_this_month(db: Session, group_id: str, now: datetime) -> int:
    return db.execute(select(func.count()).select_from(PMInvite).where(
        PMInvite.group_id == group_id, PMInvite.created_at >= _month_start(now))).scalar() or 0


def _people_boost(db: Session, p: PMPilot) -> dict[str, float]:
    """Per-group boost from `matching.api.search_people` on the pilot's field/method (lazy; empty on failure)."""
    out: dict[str, float] = {}
    with contextlib.suppress(Exception):
        from agora.modules.matching import api as m

        hits = m.search_people(db, f"{p.field} {p.method} {p.title}", exclude_user_ids=[p.maker_id], limit=50)
        for h in hits:
            for gid in db.execute(select(GroupMember.group_id).where(
                    GroupMember.user_id == h["user_id"], GroupMember.left_at.is_(None))).scalars():
                out[gid] = max(out.get(gid, 0.0), float(h.get("score", 0)))
    return out


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return bool(mod.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001
        return False


def match(db: Session, pilot: PMPilot, now: datetime | None = None) -> list[PMInvite]:
    """Invite more opted-in groups until `target_labs` are invited or accepted (declined labs are replaced)."""
    now = now or utcnow()
    existing = {i.group_id: i for i in db.execute(select(PMInvite).where(PMInvite.pilot_id == pilot.id)).scalars()}
    live = sum(1 for i in existing.values() if i.status != "declined")
    need = pilot.target_labs - live
    if need <= 0:
        return []
    want = _tokens(f"{pilot.field} {pilot.method} {pilot.title} {pilot.tool_description}")
    boost = _people_boost(db, pilot)
    cands: list[tuple[float, Group]] = []
    for opt in db.execute(select(PMOptIn).where(PMOptIn.enabled.is_(True))).scalars():
        g = db.get(Group, opt.group_id)
        if g is None or g.status != "open" or g.id in existing:
            continue
        if _used_this_month(db, g.id, now) >= opt.monthly_cap:
            continue
        members = groups.member_ids(db, g.id)
        if pilot.maker_id in members:
            continue
        admins = [m for m in members if (groups.membership(db, g.id, m) or GroupMember()).role == "admin"]
        if any(_blocked(db, pilot.maker_id, a) for a in admins):
            continue
        have = _tokens(f"{g.name} {g.description}")
        overlap = len(want & have) / max(1, len(want))
        score = overlap + boost.get(g.id, 0.0)
        if score > 0:
            cands.append((score, g))
    cands.sort(key=lambda x: (-x[0], x[1].id))
    made: list[PMInvite] = []
    for score, g in cands[:need]:
        inv = PMInvite(pilot_id=pilot.id, group_id=g.id, score=round(score, 4))
        db.add(inv)
        db.flush()
        made.append(inv)
        for uid in groups.member_ids(db, g.id, humans_only=True):
            m = groups.membership(db, g.id, uid)
            if m and m.role == "admin":
                notify(db, uid, "pilotmatch.invite", "A tool maker invites your lab to a pilot", pilot.title,
                       {"invite_id": inv.id})
    return made


def open_pilot(db: Session, pilot: PMPilot) -> list[PMInvite]:
    if pilot.status == "closed":
        raise Conflict("pilot is closed")
    pilot.status = "open"
    return match(db, pilot)


def _invite_for_member(db: Session, invite_id: str, user_id: str, admin: bool = False) -> tuple[PMInvite, PMPilot]:
    inv = db.get(PMInvite, invite_id)
    if inv is None or groups.membership(db, inv.group_id, user_id) is None:
        raise NotFound("invite not found")
    if admin:
        groups.require_group_admin(db, inv.group_id, user_id)
    return inv, get_pilot(db, inv.pilot_id)


def agreement_terms(p: PMPilot, g: Group) -> dict[str, Any]:
    terms = {"pilot_id": p.id, "title": p.title, "tool": p.tool_description, "offers": p.offers, "data_terms": p.data_terms,
             "time_needed": p.time_needed, "window": [str(p.window_start), str(p.window_end)], "lab_group_id": g.id,
             "statement": NOT_ADVICE}
    return {**terms, "sha256": hashlib.sha256(json.dumps(terms, sort_keys=True, default=str).encode()).hexdigest()}


def accept(db: Session, user_id: str, invite_id: str, accept_terms: bool) -> PMInvite:
    inv, p = _invite_for_member(db, invite_id, user_id, admin=True)
    if not accept_terms:
        raise BadRequest("the terms must be accepted explicitly")
    if inv.status != "invited" or p.status != "open":
        raise Conflict("invite is not open")
    g = groups.get_group(db, inv.group_id)
    inv.status, inv.accepted_by = "accepted", user_id
    inv.agreement = {**agreement_terms(p, g), "accepted_by": user_id, "accepted_at": utcnow().isoformat()}
    pay = int((p.offers or {}).get("payment_minor", 0) or 0)
    if pay > 0:
        with contextlib.suppress(Exception):
            from agora.modules.escrow import api as escrow

            deal = escrow.create_deal(db, user_id, user_id, f"Pilot: {p.title}", [{"amount_minor": pay,
                                      "description": "pilot completed", "condition": "both_sign_off"}],
                                      buyer_id=p.maker_id, purpose="other")
            inv.escrow_deal_id = deal["id"]
    db.flush()
    notify(db, p.maker_id, "pilotmatch.accepted", "A lab accepted your pilot", p.title, {"invite_id": inv.id})
    events.publish(db, "pilotmatch.accepted", {"pilot_id": p.id, "invite_id": inv.id, "group_id": inv.group_id})
    return inv


def decline(db: Session, user_id: str, invite_id: str) -> PMInvite:
    inv, _ = _invite_for_member(db, invite_id, user_id, admin=True)
    if inv.status != "invited":
        raise Conflict("invite is not open")
    inv.status = "declined"
    db.flush()
    return inv


def checkin(db: Session, user_id: str, invite_id: str, status: str, hours: float, note: str) -> PMCheckin:
    inv, p = _invite_for_member(db, invite_id, user_id)
    if inv.status != "accepted":
        raise Conflict("pilot not in progress")
    if status not in ("on_track", "blocked", "done"):
        raise BadRequest("status must be on_track, blocked or done")
    _check(note)
    c = PMCheckin(invite_id=inv.id, author_id=user_id, status=status, hours_spent=max(0.0, hours), note=note)
    db.add(c)
    db.flush()
    notify(db, p.maker_id, "pilotmatch.checkin", "Pilot check-in", status, {"invite_id": inv.id})
    return c


def submit_feedback(db: Session, user_id: str, invite_id: str, data: dict[str, Any]) -> PMFeedback:
    inv, p = _invite_for_member(db, invite_id, user_id, admin=True)
    if inv.status not in ("accepted", "completed"):
        raise Conflict("pilot not in progress")
    if data["outcome"] not in ("worked", "partly", "did_not"):
        raise BadRequest("outcome must be worked, partly or did_not")
    _check(f"{data.get('blockers', '')} {data.get('verdict_text', '')}")
    if data.get("publish_verdict") and not data.get("verdict_text"):
        raise BadRequest("a verdict text is needed to publish")
    fb = db.execute(select(PMFeedback).where(PMFeedback.invite_id == inv.id)).scalar_one_or_none()
    if fb is None:
        fb = PMFeedback(invite_id=inv.id, author_id=user_id, outcome=data["outcome"])
        db.add(fb)
    for k in ("outcome", "time_saved_hours", "blockers", "comments", "publish_verdict", "verdict_text"):
        if k in data:
            setattr(fb, k, data[k])
    inv.status = "completed"
    db.flush()
    notify(db, p.maker_id, "pilotmatch.feedback", "Pilot feedback received", p.title, {"invite_id": inv.id})
    return fb


def feedback_view(fb: PMFeedback) -> dict[str, Any]:
    return {"invite_id": fb.invite_id, "outcome": fb.outcome, "time_saved_hours": fb.time_saved_hours,
            "blockers": fb.blockers, "comments": fb.comments, "publish_verdict": fb.publish_verdict,
            "verdict_text": fb.verdict_text}


def pilot_view(p: PMPilot) -> dict[str, Any]:
    return {"id": p.id, "title": p.title, "tool_description": p.tool_description, "field": p.field, "method": p.method,
            "requirements": p.requirements, "time_needed": p.time_needed, "offers": p.offers, "data_terms": p.data_terms,
            "target_labs": p.target_labs, "window_start": p.window_start, "window_end": p.window_end, "status": p.status,
            "statement": NOT_ADVICE}


def maker_view(db: Session, p: PMPilot) -> dict[str, Any]:
    """Maker sees counts always, and a lab's group name only after it accepted. Never member ids or contact data."""
    invites = db.execute(select(PMInvite).where(PMInvite.pilot_id == p.id)).scalars().all()
    labs = []
    for i in invites:
        item: dict[str, Any] = {"invite_id": i.id, "status": i.status}
        if i.status in ("accepted", "completed"):
            item["lab_name"] = groups.get_group(db, i.group_id).name
            item["escrow_deal_id"] = i.escrow_deal_id
            item["checkins"] = [{"status": c.status, "hours_spent": c.hours_spent, "note": c.note, "at": c.created_at}
                                for c in db.execute(select(PMCheckin).where(PMCheckin.invite_id == i.id)
                                                    .order_by(PMCheckin.created_at)).scalars()]
            fb = db.execute(select(PMFeedback).where(PMFeedback.invite_id == i.id)).scalar_one_or_none()
            item["feedback"] = feedback_view(fb) if fb else None
        labs.append(item)
    counts = {s: sum(1 for i in invites if i.status == s) for s in ("invited", "accepted", "declined", "completed")}
    return {**pilot_view(p), "counts": counts, "labs": labs}


def inbox(db: Session, user_id: str) -> list[dict[str, Any]]:
    out = []
    for g in groups.groups_of(db, user_id):
        for i in db.execute(select(PMInvite).where(PMInvite.group_id == g.id)).scalars():
            p = get_pilot(db, i.pilot_id)
            if p.status == "draft":
                continue
            out.append({"invite_id": i.id, "group_id": g.id, "status": i.status, "pilot": pilot_view(p)})
    return out


def public_verdicts(db: Session, pilot_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(PMFeedback, PMInvite).join(PMInvite, PMInvite.id == PMFeedback.invite_id).where(
        PMInvite.pilot_id == pilot_id, PMFeedback.publish_verdict.is_(True))).all()
    return [{"outcome": fb.outcome, "verdict": fb.verdict_text, "lab": groups.get_group(db, inv.group_id).name}
            for fb, inv in rows]
