"""Awards (headline + weekly peer awards) and the visibility-filtered public view of a member's rank."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import rules as R
from . import service as svc
from .models import ReputationAward

TARGET_KINDS = {"post", "answer", "message", "assist", "missingpiece", "vault_entry", "group", "other"}


def award_view(a: ReputationAward, include_people: bool = True) -> dict[str, Any]:
    d: dict[str, Any] = {"id": a.id, "kind": a.kind, "name": R.AWARD_NAMES.get(a.kind, a.kind), "group_id": a.group_id,
                         "target_kind": a.target_kind, "target_id": a.target_id, "visible": a.visible,
                         "revoked": a.revoked_at is not None,
                         "created_at": a.created_at.isoformat() if a.created_at else None}
    if include_people:
        d.update(giver_id=a.giver_id, receiver_id=a.receiver_id, note=a.note)
    return d


def _check_note(note: str) -> None:
    if len(note) > 500:
        raise BadRequest("note too long (500 characters at most)")
    if not note:
        return
    try:
        from agora.modules.moderation import api as mod
    except ImportError:
        return
    ok, reasons = mod.check_text(note)
    if not ok:
        raise BadRequest("note not allowed: " + ", ".join(reasons))


def give(db: Session, giver_id: str, kind: str, receiver_id: str, *, giver_is_moderator: bool = False,
         group_id: str | None = None, target_kind: str | None = None, target_id: str | None = None,
         note: str = "") -> dict[str, Any]:
    rule = R.award_rule(kind)
    if rule is None:
        raise BadRequest("kind must be one of: " + ", ".join(R.rules()["awards"]))
    if giver_id == receiver_id:
        raise BadRequest("you cannot give yourself an award")
    giver, receiver = db.get(User, giver_id), db.get(User, receiver_id)
    if not svc.is_human_member(giver):
        raise Forbidden("only human members can give awards")
    if not svc.is_human_member(receiver) or svc._blocked(db, giver_id, receiver_id):
        raise NotFound("receiver not found")  # agents hold no awards; blocked pairs look the same as missing
    if target_kind is not None and target_kind not in TARGET_KINDS:
        raise BadRequest("unknown target_kind")
    note = (note or "").strip()
    _check_note(note)
    if group_id:
        groups.get_group(db, group_id)
        if not svc.recognition_enabled(db, group_id):
            raise Conflict("recognition is turned off in this group")
        if not groups.is_member(db, group_id, receiver_id):
            raise BadRequest("the receiver is not a member of that group")
    if kind == "peer":
        _check_peer(db, giver_id, group_id, rule)
    else:
        _check_headline(db, giver_id, receiver_id, kind, rule, giver_is_moderator, group_id, target_id)
    a = ReputationAward(kind=kind, giver_id=giver_id, receiver_id=receiver_id, group_id=group_id,
                        target_kind=target_kind, target_id=target_id, note=note)
    db.add(a)
    db.flush()
    svc.credit(db, receiver_id, rule.get("radiants", 0), f"award.{kind}", a.id, from_user_id=giver_id,
               group_id=group_id, capped=bool(rule.get("capped", False)))
    events.publish(db, "reputation.award_given", {"award_id": a.id, "kind": kind, "receiver_id": receiver_id,
                                                  "group_id": group_id})
    notify(db, receiver_id, "reputation.award", f"You received {R.AWARD_NAMES.get(kind, kind)}",
           "You can hide any award from your profile.", {"award_id": a.id})
    return award_view(a)


def _check_peer(db: Session, giver_id: str, group_id: str | None, rule: dict[str, Any]) -> None:
    if group_id and not groups.is_member(db, group_id, giver_id):
        raise Forbidden("you are not a member of that group")
    since = utcnow() - timedelta(days=7)
    used = db.execute(select(func.count()).select_from(ReputationAward).where(
        ReputationAward.giver_id == giver_id, ReputationAward.kind == "peer",
        ReputationAward.created_at >= since)).scalar_one()
    if used >= int(rule.get("per_week", 3)):
        raise HTTPException(status_code=429, detail="you have given all your peer awards for this week")


def _check_headline(db: Session, giver_id: str, receiver_id: str, kind: str, rule: dict[str, Any],
                    giver_is_moderator: bool, group_id: str | None, target_id: str | None) -> None:
    if rule.get("needs_group") and not group_id:
        raise BadRequest("this award is given inside a group: group_id is required")
    givers = set(rule.get("givers", []))
    allowed = giver_is_moderator and "moderator" in givers
    if not allowed and "group_admin" in givers and group_id:
        groups.require_group_admin(db, group_id, giver_id)
        allowed = True
    if not allowed:
        raise Forbidden("only " + " or ".join(sorted(givers)).replace("_", " ") + " can give this award")
    limit = rule.get("max_per_group_per_month")
    if limit and group_id:
        n = db.execute(select(func.count()).select_from(ReputationAward).where(
            ReputationAward.kind == kind, ReputationAward.group_id == group_id, ReputationAward.revoked_at.is_(None),
            ReputationAward.created_at >= utcnow() - timedelta(days=30))).scalar_one()
        if n >= int(limit):
            raise Conflict("this group already gave this award in the last 30 days")
    needs = rule.get("needs_accepted_help")
    if needs and not (target_id and svc.has_live_credit(db, receiver_id, list(needs), target_id)):
        raise BadRequest("this award needs target_id of help the receiver gave that was accepted ("
                         + ", ".join(needs) + ")")


def revoke(db: Session, award_id: str, reason: str) -> dict[str, Any]:
    a = db.get(ReputationAward, award_id)
    if a is None:
        raise NotFound("award not found")
    if a.revoked_at is None:
        a.revoked_at = utcnow()
        svc.reverse_source(db, f"award.{a.kind}", a.id, reason or "award revoked", user_id=a.receiver_id)
        db.flush()
    return award_view(a)


def set_visible(db: Session, award_id: str, user_id: str, visible: bool) -> dict[str, Any]:
    a = db.get(ReputationAward, award_id)
    if a is None or a.receiver_id != user_id:
        raise NotFound("award not found")
    a.visible = visible
    db.flush()
    return award_view(a)


def awards_for(db: Session, user_id: str, visible_only: bool = False) -> list[ReputationAward]:
    stmt = select(ReputationAward).where(ReputationAward.receiver_id == user_id, ReputationAward.revoked_at.is_(None))
    if visible_only:
        stmt = stmt.where(ReputationAward.visible.is_(True))
    return list(db.execute(stmt.order_by(ReputationAward.created_at.desc())).scalars())


def peer_awards_left(db: Session, user_id: str) -> int:
    rule = R.award_rule("peer") or {}
    used = db.execute(select(func.count()).select_from(ReputationAward).where(
        ReputationAward.giver_id == user_id, ReputationAward.kind == "peer",
        ReputationAward.created_at >= utcnow() - timedelta(days=7))).scalar_one()
    return max(0, int(rule.get("per_week", 3)) - used)


# ---- what others see --------------------------------------------------------------------------------------

def _connected(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.requests import api as requests_api

        return requests_api.are_connected(db, a, b)
    except Exception:  # noqa: BLE001 - requests missing: nobody counts as connected
        return False


def public_view(db: Session, owner_id: str, viewer_id: str | None) -> dict[str, Any] | None:
    """Rank as a viewer may see it, or None (404) for agents, unknown, inactive or blocked members."""
    owner = db.get(User, owner_id)
    if not svc.is_human_member(owner):
        return None
    if viewer_id and viewer_id != owner_id and svc._blocked(db, owner_id, viewer_id):
        return None
    s = svc.settings_view(db, owner_id)
    level = s["rank_visibility"]
    ok = viewer_id == owner_id or level == "public" or (
        level == "connections" and bool(viewer_id) and _connected(db, owner_id, viewer_id or ""))
    if not ok:
        return {"user_id": owner_id, "visible": False}
    if s["under_review"]:
        return {"user_id": owner_id, "visible": True, "under_review": True, "rank": None, "awards": []}
    r = svc.rank(db, owner_id)
    return {"user_id": owner_id, "visible": True, "under_review": False,
            "rank": {k: r[k] for k in ("tier", "level", "name", "step", "steps", "parsecs")},
            "awards": [award_view(a, include_people=False) for a in awards_for(db, owner_id, visible_only=True)
                       if a.kind != "peer"]}
