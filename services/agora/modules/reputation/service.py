"""Reputation logic: the Radiant ledger (append-only), caps, rank, visibility, event rules, export and erasure.

Humans only: AI agents never earn, give or hold Radiants. Nothing here is reachable from payments code.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import rules as R
from .models import ReputationAward, ReputationCredit, ReputationGroupSettings, ReputationSettings

# ---- settings --------------------------------------------------------------------------------------------

def settings_row(db: Session, user_id: str, create: bool = False) -> ReputationSettings | None:
    row = db.execute(select(ReputationSettings).where(ReputationSettings.user_id == user_id)).scalar_one_or_none()
    if row is None and create:
        row = ReputationSettings(user_id=user_id, rank_visibility=R.DEFAULT_VISIBILITY)
        db.add(row)
        db.flush()
    return row


def settings_view(db: Session, user_id: str) -> dict[str, Any]:
    row = settings_row(db, user_id)
    return {"rank_visibility": row.rank_visibility if row else R.DEFAULT_VISIBILITY,
            "under_review": bool(row and row.under_review), "visibility_levels": list(R.VISIBILITY_LEVELS)}


def set_visibility(db: Session, user_id: str, level: str) -> dict[str, Any]:
    if level not in R.VISIBILITY_LEVELS:
        raise BadRequest("rank_visibility must be one of: " + ", ".join(R.VISIBILITY_LEVELS))
    settings_row(db, user_id, create=True).rank_visibility = level  # type: ignore[union-attr]
    db.flush()
    return settings_view(db, user_id)


def recognition_enabled(db: Session, group_id: str | None) -> bool:
    if not group_id:
        return True
    row = db.execute(select(ReputationGroupSettings).where(ReputationGroupSettings.group_id == group_id)).scalar_one_or_none()
    return row is None or row.recognition_enabled


def set_recognition(db: Session, group_id: str, enabled: bool) -> dict[str, Any]:
    row = db.execute(select(ReputationGroupSettings).where(ReputationGroupSettings.group_id == group_id)).scalar_one_or_none()
    if row is None:
        row = ReputationGroupSettings(group_id=group_id)
        db.add(row)
    row.recognition_enabled = enabled
    db.flush()
    return {"group_id": group_id, "recognition_enabled": enabled}


# ---- eligibility ----------------------------------------------------------------------------------------

def is_human_member(user: User | None) -> bool:
    return bool(user and not user.is_agent and user.status == "active")


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return mod.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001 - moderation missing: no blocks known
        return False


# ---- ledger ---------------------------------------------------------------------------------------------

def _live(db: Session, user_id: str | None, source_key: str) -> list[ReputationCredit]:
    """Credits for this key that have not been reversed."""
    stmt = select(ReputationCredit).where(ReputationCredit.source_key == source_key, ReputationCredit.reverses_id.is_(None))
    if user_id is not None:
        stmt = stmt.where(ReputationCredit.user_id == user_id)
    rows = db.execute(stmt).scalars().all()
    if not rows:
        return []
    undone = set(db.execute(select(ReputationCredit.reverses_id).where(
        ReputationCredit.reverses_id.in_([r.id for r in rows]))).scalars())
    return [r for r in rows if r.id not in undone]


def _sum(db: Session, *where: Any) -> int:
    return int(db.execute(select(func.coalesce(func.sum(ReputationCredit.amount), 0)).where(*where)).scalar_one())


def credit(db: Session, user_id: str, amount: float, source_event: str, source_id: str, *, from_user_id: str | None = None,
           group_id: str | None = None, capped: bool = True, reason: str = "") -> ReputationCredit | None:
    """Grant Radiants once per (user, source). Returns the row, or None when nothing may be granted at all."""
    key = f"{source_event}:{source_id}"
    user = db.get(User, user_id)
    if not is_human_member(user):  # agents never earn; banned members are frozen; deleted members gone
        return None
    if from_user_id:
        if from_user_id == user_id:
            return None
        giver = db.get(User, from_user_id)
        if giver is None or giver.is_agent or giver.owner_user_id == user_id:
            return None  # help "confirmed" by an AI agent (or by your own agent) is not confirmation
        if _blocked(db, user_id, from_user_id):
            return None
    if not recognition_enabled(db, group_id):
        return None
    if _live(db, user_id, key):
        return None  # idempotent: the same event delivered twice credits once
    requested = max(0, math.floor(amount + 0.5))
    granted = requested
    if capped:
        granted = min(granted, _cap_room(db, user_id, from_user_id))
    row = ReputationCredit(user_id=user_id, amount=granted, requested=requested, source_event=source_event,
                           source_id=source_id, source_key=key, from_user_id=from_user_id, group_id=group_id,
                           reason=reason[:300])
    db.add(row)
    db.flush()
    _after_change(db, user_id)
    return row


def _cap_room(db: Session, user_id: str, from_user_id: str | None) -> int:
    c, now = R.caps(), utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    room = c["person_radiants_per_day"] - _sum(db, ReputationCredit.user_id == user_id, ReputationCredit.amount > 0,
                                                ReputationCredit.created_at >= day_start)
    if from_user_id:
        since = now - timedelta(days=c["pair_window_days"])
        room = min(room, c["pair_radiants_per_window"] - _sum(
            db, ReputationCredit.user_id == user_id, ReputationCredit.from_user_id == from_user_id,
            ReputationCredit.created_at >= since))
    return max(0, room)


def reverse(db: Session, credit_id: str, reason: str) -> ReputationCredit | None:
    """Append a negative row that undoes a credit. Idempotent; returns None if it was already reversed."""
    row = db.get(ReputationCredit, credit_id)
    if row is None or row.reverses_id is not None or row not in _live(db, row.user_id, row.source_key):
        return None
    back = ReputationCredit(user_id=row.user_id, amount=-row.amount, requested=0, source_event=row.source_event,
                            source_id=row.source_id, source_key=row.source_key, from_user_id=row.from_user_id,
                            group_id=row.group_id, reverses_id=row.id, reason=reason[:300])
    db.add(back)
    db.flush()
    return back


def reverse_source(db: Session, source_event: str, source_id: str, reason: str, user_id: str | None = None) -> int:
    n = 0
    for row in _live(db, user_id, f"{source_event}:{source_id}"):
        n += reverse(db, row.id, reason) is not None
    return n


def has_live_credit(db: Session, user_id: str, source_events: list[str], source_id: str) -> bool:
    return any(_live(db, user_id, f"{e}:{source_id}") for e in source_events)


# ---- event rules (data/rules.json) ---------------------------------------------------------------------

def _source_id(rule: dict[str, Any], payload: dict[str, Any]) -> str | None:
    parts = [payload.get(f) for f in rule["source_id"]]
    return None if any(p in (None, "") for p in parts) else ":".join(str(p) for p in parts)


def apply_event(db: Session, event: str, payload: dict[str, Any]) -> None:
    for rule in R.earn_rules(event):
        earner, src = payload.get(rule["earner"]), _source_id(rule, payload)
        if not earner or src is None:
            continue
        when = rule.get("when") or {}
        if any(payload.get(k) != v for k, v in when.items()):
            if rule.get("otherwise") == "reverse":
                reverse_source(db, event, src, "source undone", user_id=earner)
            continue
        amount = float(rule["amount"])
        if rule.get("multiply_by"):
            amount *= float(payload.get(rule["multiply_by"], 1) or 0)
        credit(db, earner, amount, event, src, from_user_id=payload.get(rule.get("from", "")) or None,
               group_id=payload.get(rule.get("group", "")) or None)
    for rule in R.reverse_rules(event):
        src = _source_id(rule, payload)
        if src is not None:
            reverse_source(db, rule["undoes"], src, f"undone by {event}")


# ---- rank -----------------------------------------------------------------------------------------------

def radiants(db: Session, user_id: str) -> int:
    return _sum(db, ReputationCredit.user_id == user_id)


def recent_radiants(db: Session, user_id: str, days: int = 365) -> int:
    return _sum(db, ReputationCredit.user_id == user_id, ReputationCredit.created_at >= utcnow() - timedelta(days=days))


def _step(db: Session, user_id: str, total: int) -> int:
    step = R.step_for(total)
    first_bombadil = 4 * len(R.LEVELS) + 1
    if step >= first_bombadil and R.rules().get("bombadil_requires_nod"):
        row = settings_row(db, user_id)
        if not (row and row.bombadil_nod):
            step = first_bombadil - 1
    return step


def rank(db: Session, user_id: str) -> dict[str, Any]:
    total = radiants(db, user_id)
    step = _step(db, user_id, total)
    tier, level = R.name_of(step)
    t = R.thresholds()
    nxt = t[step] if step < len(t) else None
    base = t[step - 1]
    progress = 1.0 if nxt is None else round(max(0, total - base) / (nxt - base), 3)
    out = {"tier": tier, "level": level, "name": f"{tier} · {level}", "step": step, "steps": len(t),
           "radiants": total, "parsecs": total // R.RADIANTS_PER_PARSEC, "next_at": nxt, "progress": min(progress, 1.0)}
    out["next_name"] = " · ".join(R.name_of(step + 1)) if nxt is not None else None
    return out


def _after_change(db: Session, user_id: str) -> None:
    r = rank(db, user_id)
    row = settings_row(db, user_id, create=True)
    assert row is not None
    if r["step"] <= row.highest_step:
        return
    row.highest_step = r["step"]
    db.flush()
    events.publish(db, "reputation.rank_changed", {"user_id": user_id, "step": r["step"], "tier": r["tier"],
                                                   "level": r["level"]})
    notify(db, user_id, "reputation.rank_up", f"You reached {r['name']}",
           "Finn is waving. Thank you for the help you gave.", {"step": r["step"]})


def unlocks(db: Session, user_id: str) -> list[str]:
    days = int(R.rules().get("unlock_window_days", 365))
    tier, _ = R.name_of(R.step_for(recent_radiants(db, user_id, days)))
    return R.unlocks_for_tier(tier)


def chronons(db: Session, user_id: str) -> int:
    """Calendar months with at least one Radiant from someone else. Never resets."""
    rows = db.execute(select(ReputationCredit.created_at).where(
        ReputationCredit.user_id == user_id, ReputationCredit.amount > 0,
        ReputationCredit.from_user_id.is_not(None))).scalars().all()
    return len({(d.year, d.month) for d in rows if isinstance(d, datetime)})


def vectors(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Share of Radiants by field of the people helped. Fields only, never names; shown to the member only."""
    try:
        from agora.modules.matching import api as matching_api
    except Exception:  # noqa: BLE001
        return []
    by_from: Counter[str] = Counter()
    for frm, amt in db.execute(select(ReputationCredit.from_user_id, ReputationCredit.amount).where(
            ReputationCredit.user_id == user_id, ReputationCredit.from_user_id.is_not(None))).all():
        by_from[frm] += amt
    by_field: Counter[str] = Counter()
    for frm, amt in by_from.items():
        try:
            fields = sorted(matching_api.fields_of(db, frm))
        except Exception:  # noqa: BLE001
            fields = []
        for f in fields:
            by_field[f] += amt / len(fields)
    total = sum(v for v in by_field.values() if v > 0)
    return [{"field": f, "share": round(v / total, 2)} for f, v in by_field.most_common(5) if v > 0] if total else []


# ---- export / erasure -----------------------------------------------------------------------------------

def credit_view(c: ReputationCredit) -> dict[str, Any]:
    return {"id": c.id, "amount": c.amount, "requested": c.requested, "source_event": c.source_event,
            "source_id": c.source_id, "reversal": c.reverses_id is not None, "reason": c.reason,
            "created_at": c.created_at.isoformat() if c.created_at else None}


def recent_credits(db: Session, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.execute(select(ReputationCredit).where(ReputationCredit.user_id == user_id)
                      .order_by(ReputationCredit.created_at.desc()).limit(limit)).scalars().all()
    return [credit_view(c) for c in rows]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    from .awards import award_view

    credits = db.execute(select(ReputationCredit).where(ReputationCredit.user_id == user_id)).scalars().all()
    rec = db.execute(select(ReputationAward).where(ReputationAward.receiver_id == user_id)).scalars().all()
    given = db.execute(select(ReputationAward).where(ReputationAward.giver_id == user_id)).scalars().all()
    return {"radiants": radiants(db, user_id), "credits": [credit_view(c) for c in credits],
            "awards_received": [award_view(a) for a in rec], "awards_given": [award_view(a) for a in given],
            "settings": settings_view(db, user_id)}


def delete_user_data(db: Session, user_id: str) -> int:
    """Spec 4: remove the member's ledger rows and settings, and the awards given by them (reversing their Radiants)."""
    n = 0
    for a in db.execute(select(ReputationAward).where(ReputationAward.giver_id == user_id)).scalars().all():
        reverse_source(db, f"award.{a.kind}", a.id, "giver deleted their account", user_id=a.receiver_id)
        db.delete(a)
        n += 1
    n += db.execute(delete(ReputationAward).where(ReputationAward.receiver_id == user_id)).rowcount or 0
    n += db.execute(delete(ReputationCredit).where(ReputationCredit.user_id == user_id)).rowcount or 0
    db.execute(update(ReputationCredit).where(ReputationCredit.from_user_id == user_id).values(from_user_id=None))
    n += db.execute(delete(ReputationSettings).where(ReputationSettings.user_id == user_id)).rowcount or 0
    db.flush()
    return n
