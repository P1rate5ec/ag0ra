"""Release rules so nothing gets stuck: passed automatic checks and time-outs.

- Passed check: hash match, seal released, a `referee.api.run_check` result, or a House Exam/Score threshold
  releases a delivered milestone without waiting for the buyer.
- Time-outs (`tick(db, now)`, idempotent): buyer silent through the review window after delivery -> release to
  the seller; seller misses the delivery deadline plus grace -> refund to the buyer. Disputed deals are frozen.
Card: the processor pays out / refunds. Crypto: a spend is prepared and needs two of the three keys.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import Conflict
from agora.core.ids import utcnow

from . import compliance, money
from .models import EscrowDeal, EscrowMilestone
from .providers import get_card_provider

log = logging.getLogger("agora.escrow")
AUTOMATIC = ("hash_match", "seal_unsealed", "referee_check", "score_threshold")


def _aware(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def automatic_check(db: Session, ms: EscrowMilestone) -> tuple[bool, str]:
    params, ev = ms.condition_params or {}, ms.evidence or {}
    if ms.condition == "score_threshold":
        score = ev.get("score")  # set only by record_score (system/api), never by the seller's delivery route
        if score is None:
            return False, "no score result recorded yet"
        ok = float(score) >= float(params["threshold"])
        return ok, f"score {score} {'meets' if ok else 'is below'} threshold {params['threshold']}"
    if ms.condition == "referee_check":
        # result of referee.api.run_check(..., origin="escrow", origin_ref=milestone id), fed by record_referee_result
        res = ev.get("referee")
        if not res:
            return False, "no referee result recorded yet"
        answers = res.get("answers") or {}
        passed = bool(answers) and bool(res.get("output_valid", True)) and all(v == "yes" for v in answers.values())
        return passed, "referee check passed" if passed else "referee check failed"
    from .settlement import condition_met

    return condition_met(db, ms)


def record_score(db: Session, deal_id: str, milestone_id: str, score: float, source: str) -> dict:
    """Called by a trusted module (House Exam / Score) with the measured result for a score_threshold milestone."""
    from .service import get_deal, get_milestone, record

    deal = get_deal(db, deal_id)
    ms = get_milestone(db, deal, milestone_id)
    if ms.condition != "score_threshold":
        raise Conflict("this milestone is not checked by a score")
    ms.evidence = {**(ms.evidence or {}), "score": float(score), "score_source": source[:64]}
    record(db, deal, None, "score_recorded", None, milestone_id=ms.id, score=float(score), source=source[:64])
    return {"milestone_id": ms.id, "score": float(score)}


def record_referee_result(db: Session, deal_id: str, milestone_id: str, result: dict) -> dict:
    """Store a `referee.api.run_check` result (answers yes/no/cannot_say per question) for a referee_check milestone.
    Pass = every answer is "yes" and the output is valid. Only pass/fail and the answers are kept."""
    from .service import get_deal, get_milestone, record

    deal = get_deal(db, deal_id)
    ms = get_milestone(db, deal, milestone_id)
    if ms.condition != "referee_check":
        raise Conflict("this milestone is not checked by the referee")
    kept = {"answers": {str(k): str(v) for k, v in (result.get("answers") or {}).items()},
            "output_valid": bool(result.get("output_valid", True)), "session_id": result.get("session_id")}
    ms.evidence = {**(ms.evidence or {}), "referee": kept}
    record(db, deal, None, "referee_recorded", None, milestone_id=ms.id, session_id=kept["session_id"])
    return {"milestone_id": ms.id, "passed": automatic_check(db, ms)[0] if ms.state == "delivered" else None}


def _settle(db: Session, deal: EscrowDeal, ms: EscrowMilestone, actor: str | None, outcome: str) -> None:
    """Pay out (outcome check_release/timeout_release) or refund (timeout_refund) one milestone."""
    from .service import record
    from .settlement import _maybe_finish

    key = f"{outcome}:{ms.id}"
    refund = outcome == "timeout_refund"
    if deal.rail == "card" or deal.provider == "group_wallet":
        prov = get_card_provider()
        hold = deal.hold_ref or f"wallet:{deal.id}"
        if refund:
            res = prov.refund(hold, ms.amount_minor, key, seller_account=deal.seller_account)
            ms.payout = {"gross": ms.amount_minor, "buyer_refund": ms.amount_minor, "fee": 0, "seller_net": 0,
                         "ref": res.get("ref"), "outcome": outcome}
            ms.state = "refunded"
        else:
            br = money.release_breakdown(ms.amount_minor, deal.fee_bps)
            res = prov.release(hold, deal.seller_account or f"seller:{deal.seller_id}", br["gross"], br["fee"], key,
                               currency=deal.currency)
            ms.payout, ms.state = {**br, "ref": res.get("ref"), "outcome": outcome}, "released"
        record(db, deal, actor, "milestone_refunded" if refund else "milestone_released", None, idem_key=key,
               milestone_id=ms.id, reason=outcome)
        _maybe_finish(db, deal, actor)
        return
    if refund:
        outputs = {"buyer": ms.amount_minor}
        payout = {"gross": ms.amount_minor, "buyer_refund": ms.amount_minor, "fee": 0, "seller_net": 0}
    else:
        payout = money.release_breakdown(ms.amount_minor, deal.fee_bps)
        outputs = {"seller": payout["seller_net"], "agora_fee": payout["fee"]}
    from .settlement import _build

    pid = _build(deal, outputs)
    ms.payout, ms.state = {**payout, "psbt_id": pid, "outcome": outcome}, "releasing"
    record(db, deal, actor, "spend_prepared", None, idem_key=key, milestone_id=ms.id, reason=outcome)


def release_on_check(db: Session, deal_id: str, milestone_id: str, user_id: str | None) -> EscrowMilestone:
    """A passed automatic check releases the milestone (any party, or the system with user_id=None)."""
    from .killswitch import require_payments_open

    require_payments_open(db)
    from .service import get_deal, get_milestone, require_role

    deal = get_deal(db, deal_id)
    if user_id is not None:
        require_role(db, deal, user_id)
    ms = get_milestone(db, deal, milestone_id)
    if ms.state in ("released", "releasing"):
        return ms
    if deal.state != "in_progress" or ms.state != "delivered":
        raise Conflict("only a delivered milestone of an active deal can be released")
    if ms.condition not in AUTOMATIC:
        raise Conflict("this milestone is accepted by the buyer, not by an automatic check")
    if deal.rail == "card" and compliance.kyc_required(deal) and not deal.kyc_cleared:
        raise Conflict("the payment partner's identity check is still pending")
    ok, why = automatic_check(db, ms)
    if not ok:
        raise Conflict(f"acceptance check not passed: {why}")
    _settle(db, deal, ms, user_id, "check_release")
    return ms


def _deadline(deal: EscrowDeal, ms: EscrowMilestone) -> datetime | None:
    return _aware(ms.deadline) or _aware(((deal.meta or {}).get("card") or {}).get("delivery_deadline"))


def tick(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """Apply time-outs. Safe to run repeatedly: each milestone moves at most once. Does nothing while the
    "payments" kill switch is on (time-outs are applied on the first tick after it is turned off)."""
    from .killswitch import payments_paused

    if payments_paused(db):
        return []
    now = _aware(now) or utcnow()
    cfg = compliance.get_config()
    actions: list[dict[str, Any]] = []
    deals = db.execute(select(EscrowDeal).where(EscrowDeal.state.in_(("funded", "in_progress")))).scalars().all()
    for deal in deals:
        card = (deal.meta or {}).get("card") or {}
        window = timedelta(hours=int(card.get("review_window_hours") or cfg.default_review_window_hours))
        grace = timedelta(hours=int(card.get("grace_hours") if card.get("grace_hours") is not None
                                    else cfg.default_grace_hours))
        from .service import milestones

        for ms in milestones(db, deal.id):
            if deal.state not in ("funded", "in_progress"):
                break
            if ms.state == "delivered":
                delivered = _aware((ms.evidence or {}).get("delivered_at"))
                if not delivered or now < delivered + window:
                    continue
                if deal.rail == "card" and compliance.kyc_required(deal) and not deal.kyc_cleared:
                    continue
                if ms.condition in AUTOMATIC and not automatic_check(db, ms)[0]:
                    continue  # a failed automatic check never pays out by silence
                _settle(db, deal, ms, None, "timeout_release")
                actions.append({"deal_id": deal.id, "milestone_id": ms.id, "action": "timeout_release"})
            elif ms.state == "pending":
                dl = _deadline(deal, ms)
                if dl and now >= dl + grace:
                    _settle(db, deal, ms, None, "timeout_refund")
                    actions.append({"deal_id": deal.id, "milestone_id": ms.id, "action": "timeout_refund"})
    db.flush()
    return actions
