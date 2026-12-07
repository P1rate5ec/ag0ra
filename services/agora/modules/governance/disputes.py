"""Dispute ladder: 1 group vote -> 2 neutral mediator -> 3 arbitration referral (money disputes, record only)."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.notify import notify

from . import service
from .models import GovDispute, GovMediationNote, GovMediator

log = logging.getLogger("agora.governance")
ARBITRATION_NOTE = ("Arbitration referral recorded only. Choosing and engaging an external arbitration provider is a human/legal "
                    "decision (see docs/NEEDS_HUMAN.md). Agora is not an arbitrator and holds no funds.")


def _get(db: Session, dispute_id: str) -> GovDispute:
    d = db.get(GovDispute, dispute_id)
    if d is None:
        raise NotFound("dispute not found")
    return d


def _can_see(db: Session, d: GovDispute, user_id: str) -> bool:
    if user_id in d.parties or user_id == d.opened_by or user_id == d.mediator_id:
        return True
    return bool(d.group_id and groups.is_member(db, d.group_id, user_id))


def open_dispute(db: Session, opened_by: str, subject_kind: str, subject_id: str, parties: list[str], statement: str,
                 group_id: str | None = None, money: bool = False) -> GovDispute:
    parties = list(dict.fromkeys([*parties, opened_by]))
    if len(parties) < 2:
        raise BadRequest("a dispute needs at least two parties")
    if not statement.strip():
        raise BadRequest("statement required")
    if group_id:
        gm = set(groups.member_ids(db, group_id))
        groups.require_member(db, group_id, opened_by)
        if not set(parties) <= gm:
            raise BadRequest("all parties must be members of the group for a group vote")
    d = GovDispute(opened_by=opened_by, group_id=group_id, subject_kind=subject_kind[:32], subject_id=subject_id[:128],
                   parties=parties, statement=statement[:5000], money=money)
    db.add(d)
    db.flush()
    events.publish(db, "governance.dispute_opened", {"dispute_id": d.id, "subject_kind": subject_kind, "subject_id": subject_id})
    if group_id:
        p = service.propose(db, group_id, opened_by, "dispute_step1", {"dispute_id": d.id},
                            f"Dispute on {subject_kind}: do you accept the opener's position?")
        d.proposal_id = p.id
    else:
        _escalate_to_mediation(db, d)
    db.flush()
    return d


def _h_step1(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    d = _get(db, p["payload"]["dispute_id"])
    _resolve(db, d, "group_vote")
    return {"dispute_id": d.id, "resolved": True}


def on_vote_closed(db: Session, payload: dict[str, Any]) -> None:
    """Called by handlers.py for every closed vote; escalates a dispute whose step-1 vote did not pass."""
    if payload.get("action") != "dispute_step1" or payload.get("passed"):
        return
    p = service.get_proposal(db, payload["proposal_id"])
    d = _get(db, p.payload["dispute_id"])
    if d.status == "group_vote":
        _escalate_to_mediation(db, d)


service.register_action("dispute_step1", _h_step1)


def volunteer(db: Session, user_id: str, note: str = "", active: bool = True) -> GovMediator:
    m = db.execute(select(GovMediator).where(GovMediator.user_id == user_id)).scalar_one_or_none()
    if m is None:
        m = GovMediator(user_id=user_id, active=active, note=note[:500])
        db.add(m)
    else:
        m.active, m.note = active, note[:500]
    db.flush()
    if active:
        for d in db.execute(select(GovDispute).where(GovDispute.status == "awaiting_mediator")).scalars():
            _assign_mediator(db, d)
    return m


def _conflicted(db: Session, candidate: str, parties: list[str]) -> bool:
    if candidate in parties:
        return True
    try:
        from agora.modules.moderation import api as mod
        from agora.modules.requests import api as req
    except Exception:  # noqa: BLE001 - modules not built yet: fall back to group check only
        req = mod = None
    mine = {g.id for g in groups.groups_of(db, candidate)}
    for p in parties:
        if mine & {g.id for g in groups.groups_of(db, p)}:
            return True
        try:
            if req is not None and req.are_connected(db, candidate, p):
                return True
            if mod is not None and mod.is_blocked(db, candidate, p):
                return True
        except Exception:  # noqa: BLE001
            log.info("conflict check via other module failed; ignoring")
    return False


def _assign_mediator(db: Session, d: GovDispute) -> bool:
    pool = db.execute(select(GovMediator).where(GovMediator.active.is_(True))).scalars().all()
    ok = [m.user_id for m in pool if not _conflicted(db, m.user_id, d.parties)]
    if not ok:
        return False
    load = dict(db.execute(select(GovDispute.mediator_id, func.count()).where(
        GovDispute.status == "mediation", GovDispute.mediator_id.in_(ok)).group_by(GovDispute.mediator_id)).all())
    d.mediator_id = min(ok, key=lambda u: (load.get(u, 0), u))
    d.status = "mediation"
    notify(db, d.mediator_id, "governance.mediation_assigned", "You were assigned as a mediator",
           "A neutral mediation needs you. You see the statement and parties only.", {"dispute_id": d.id})
    for u in d.parties:
        notify(db, u, "governance.mediator_assigned", "A mediator has been assigned to your dispute", "", {"dispute_id": d.id})
    return True


def _escalate_to_mediation(db: Session, d: GovDispute) -> None:
    d.step = 2
    d.status = "awaiting_mediator"
    _assign_mediator(db, d)
    events.publish(db, "governance.dispute_escalated", {"dispute_id": d.id, "step": 2})


def add_note(db: Session, dispute_id: str, mediator_id: str, note: str) -> None:
    d = _get(db, dispute_id)
    if d.mediator_id != mediator_id:
        raise Forbidden("only the assigned mediator can add notes")
    db.add(GovMediationNote(dispute_id=d.id, mediator_id=mediator_id, note=note[:5000]))
    db.flush()


def notes(db: Session, dispute_id: str, mediator_id: str) -> list[dict[str, Any]]:
    d = _get(db, dispute_id)
    if d.mediator_id != mediator_id:
        raise Forbidden("mediation notes are private to the mediator")
    rows = db.execute(select(GovMediationNote).where(GovMediationNote.dispute_id == d.id)
                      .order_by(GovMediationNote.created_at)).scalars()
    return [{"id": n.id, "note": n.note, "created_at": n.created_at.isoformat()} for n in rows]


def propose_resolution(db: Session, dispute_id: str, mediator_id: str, resolution: str) -> GovDispute:
    d = _get(db, dispute_id)
    if d.mediator_id != mediator_id or d.status != "mediation":
        raise Forbidden("only the assigned mediator can propose a resolution")
    d.resolution, d.responses = resolution[:5000], {}
    for u in d.parties:
        notify(db, u, "governance.resolution_proposed", "A resolution was proposed", resolution[:200], {"dispute_id": d.id})
    db.flush()
    return d


def respond(db: Session, dispute_id: str, user_id: str, accept: bool) -> GovDispute:
    d = _get(db, dispute_id)
    if user_id not in d.parties:
        raise Forbidden("only the parties can respond")
    if d.status != "mediation" or not d.resolution:
        raise Conflict("no resolution is open for response")
    if user_id in d.responses:
        raise Conflict("already responded")
    d.responses = {**d.responses, user_id: "accept" if accept else "reject"}
    if not accept:
        _escalate_to_arbitration(db, d)
    elif all(d.responses.get(u) == "accept" for u in d.parties):
        _resolve(db, d, "mediation")
    db.flush()
    return d


def _escalate_to_arbitration(db: Session, d: GovDispute) -> None:
    if d.money:
        d.step, d.status = 3, "arbitration_referred"
        d.arbitration_ref = f"ARB-{d.id[:8]}"
        log.info("arbitration referral recorded for dispute %s", d.id)
        events.publish(db, "governance.dispute_escalated", {"dispute_id": d.id, "step": 3})
    else:
        d.status, d.outcome = "unresolved", "no_agreement"
        events.publish(db, "governance.dispute_resolved", {"dispute_id": d.id, "resolved": False, "outcome": d.outcome,
                                                           "subject_kind": d.subject_kind, "subject_id": d.subject_id})


def _structured(resolution: str | None) -> dict[str, Any] | str | None:
    """A mediator resolution may be JSON {"buyer_bps", "seller_bps", ...}: pass it on as a dict (escrow applies it)."""
    import json

    if not resolution:
        return None
    try:
        val = json.loads(resolution)
    except ValueError:
        return resolution
    if isinstance(val, dict) and {"buyer_bps", "seller_bps"} <= set(val):
        try:
            b, sl = int(val["buyer_bps"]), int(val["seller_bps"])
        except (TypeError, ValueError):
            return resolution
        if b >= 0 and sl >= 0 and b + sl == 10000:
            return {**val, "buyer_bps": b, "seller_bps": sl}
    return resolution


def _resolve(db: Session, d: GovDispute, how: str) -> None:
    d.status, d.outcome = "resolved", how
    events.publish(db, "governance.dispute_resolved", {"dispute_id": d.id, "resolved": True, "outcome": how,
                                                       "subject_kind": d.subject_kind, "subject_id": d.subject_id,
                                                       "resolution": _structured(d.resolution)})
    for u in d.parties:
        notify(db, u, "governance.dispute_resolved", "Dispute resolved", how, {"dispute_id": d.id})


def dispute_status(db: Session, dispute_id: str, viewer_id: str | None = None) -> dict[str, Any]:
    d = _get(db, dispute_id)
    if viewer_id is not None and not _can_see(db, d, viewer_id):
        raise Forbidden("not a party to this dispute")
    out: dict[str, Any] = {
        "id": d.id, "subject_kind": d.subject_kind, "subject_id": d.subject_id, "parties": d.parties, "statement": d.statement,
        "step": d.step, "status": d.status, "money": d.money, "group_id": d.group_id, "proposal_id": d.proposal_id,
        "mediator_assigned": d.mediator_id is not None, "resolution": d.resolution or None, "responses": d.responses,
        "outcome": d.outcome or None, "you_mediate": viewer_id is not None and viewer_id == d.mediator_id}
    if d.status == "arbitration_referred":
        out["arbitration"] = {"ref": d.arbitration_ref, "note": ARBITRATION_NOTE}
    if viewer_id is not None and viewer_id == d.mediator_id:
        out["mediator_id"] = d.mediator_id
    return out


def disputes_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(GovDispute).order_by(GovDispute.created_at.desc())).scalars().all()
    return [dispute_status(db, d.id, user_id) for d in rows if user_id in d.parties or user_id == d.mediator_id or user_id == d.opened_by]
