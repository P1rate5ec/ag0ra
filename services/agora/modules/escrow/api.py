"""Functions other modules may call. Agora never holds or moves funds itself (see README)."""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import service
from .models import EscrowDeal, EscrowEvent


def create_deal(db: Session, created_by: str, seller_id: str, title: str, milestones: list[dict],
                buyer_id: str | None = None, buyer_group_id: str | None = None, description: str = "",
                purpose: str = "other", currency: str = "USD", rail: str = "card",
                fee_bps: int | None = None, network: str | None = None, card: dict | None = None,
                arbiter_id: str | None = None, agent_id: str | None = None) -> dict:
    """Create a draft deal. milestones: [{amount_minor, description, condition, params, deadline}].

    card: Deal Card terms {deliverable, check, licence{terms, ipregistry_record_ids}, review_window_hours,
    delivery_deadline, grace_hours, expertise}. arbiter_id: named arbiter (must accept before funding).
    agent_id: pass when an AI agent initiates; requires passport.api.authorize_spend, else Forbidden."""
    deal = service.create_deal(db, created_by, seller_id, title, milestones, buyer_id=buyer_id,
                               buyer_group_id=buyer_group_id, description=description, purpose=purpose,
                               currency=currency, rail=rail, fee_bps=fee_bps, network=network, card=card,
                               arbiter_id=arbiter_id, agent_id=agent_id)
    return deal_status(db, deal.id)


def deal_status(db: Session, deal_id: str) -> dict:
    deal = service.get_deal(db, deal_id)
    return {
        "id": deal.id, "state": deal.state, "outcome": deal.outcome, "title": deal.title,
        "description": deal.description, "purpose": deal.purpose, "rail": deal.rail, "currency": deal.currency,
        "total_minor": deal.total_minor, "fee_bps": deal.fee_bps, "buyer_id": deal.buyer_id,
        "buyer_group_id": deal.buyer_group_id, "seller_id": deal.seller_id, "created_by": deal.created_by,
        "buyer_signed": deal.buyer_signed_at is not None, "seller_signed": deal.seller_signed_at is not None,
        "dispute_id": deal.dispute_id, "network": deal.network, "address": deal.address,
        "descriptor": deal.descriptor, "witness_script": deal.witness_script,
        "pubkeys": {"buyer": deal.buyer_pubkey, "seller": deal.seller_pubkey, "agora": deal.agora_pubkey,
                    "arbiter": ((deal.meta or {}).get("arbiter") or {}).get("pubkey")},
        "key_mode": (deal.meta or {}).get("key_mode"),
        "arbiter": {k: v for k, v in ((deal.meta or {}).get("arbiter") or {}).items() if k in ("user_id", "status")}
        or None,
        "card": (deal.meta or {}).get("card"),
        "milestones": [
            {"id": m.id, "position": m.position, "amount_minor": m.amount_minor, "description": m.description,
             "condition": m.condition, "params": m.condition_params,
             "deadline": m.deadline.isoformat() if m.deadline else None, "state": m.state,
             "evidence": m.evidence, "payout": {k: v for k, v in (m.payout or {}).items()}}
            for m in service.milestones(db, deal.id)
        ],
    }


def export_user_data(db: Session, user_id: str) -> dict:
    deals = db.execute(select(EscrowDeal).where(or_(EscrowDeal.buyer_id == user_id, EscrowDeal.seller_id == user_id,
                                                    EscrowDeal.created_by == user_id))).scalars().all()
    out = []
    for d in deals:
        status = deal_status(db, d.id)
        status["audit"] = [{"action": e.action, "from": e.from_state, "to": e.to_state, "actor_is_you": e.actor_id == user_id,
                            "at": e.created_at.isoformat() if e.created_at else None}
                           for e in db.execute(select(EscrowEvent).where(EscrowEvent.deal_id == d.id)
                                               .order_by(EscrowEvent.created_at)).scalars()]
        out.append(status)
    return {"escrow_deals": out}


# --- wave 2 additions (Deal Card, arbiter, release rules); existing functions above are unchanged -----
def deal_card(db: Session, deal_id: str, viewer_id: str) -> dict:
    """The complete Deal Card as the viewer (buyer, seller or named arbiter) may see it; NotFound otherwise."""
    from . import dealcard

    return dealcard.build_card(db, deal_id, viewer_id)


def nominate_arbiter(db: Session, deal_id: str, user_id: str, arbiter_id: str) -> dict:
    """A party names the arbiter (draft/proposed). Conflict-checked; resets both signatures."""
    from . import dealcard

    dealcard.nominate_arbiter(db, deal_id, user_id, arbiter_id)
    return deal_status(db, deal_id)


def arbiter_respond(db: Session, deal_id: str, arbiter_id: str, accept: bool, pubkey: str | None = None) -> dict:
    from . import dealcard

    dealcard.respond_arbiter(db, deal_id, arbiter_id, accept, pubkey)
    return deal_status(db, deal_id)


def arbiter_conflicts(db: Session, deal_id: str, candidate_id: str) -> list[str]:
    from . import dealcard

    return dealcard.conflicts(db, service.get_deal(db, deal_id), candidate_id)


def arbiter_decide(db: Session, deal_id: str, arbiter_id: str, outcome: str, buyer_bps: int | None = None) -> dict:
    """outcome in {"pay_seller", "refund_buyer", "split"} only."""
    from . import dealcard

    return dealcard.decide(db, deal_id, arbiter_id, outcome, buyer_bps)


def propose(db: Session, deal_id: str, user_id: str) -> dict:
    service.propose(db, deal_id, user_id)
    return deal_status(db, deal_id)


def sign(db: Session, deal_id: str, user_id: str) -> dict:
    """Caller must have checked the user is a human (require_human)."""
    service.sign(db, deal_id, user_id)
    return deal_status(db, deal_id)


def fund(db: Session, deal_id: str, user_id: str, idem_key: str | None = None) -> dict:
    return service.fund(db, deal_id, user_id, idem_key=idem_key)


def mark_funded(db: Session, deal_id: str, source: str = "card") -> dict:
    """For orchestrators/tests: record that the processor confirmed funding (normally the card webhook)."""
    service.mark_funded(db, service.get_deal(db, deal_id), source)
    return deal_status(db, deal_id)


def deliver(db: Session, deal_id: str, milestone_id: str, user_id: str, file_hashes: list[str] | None = None,
            seal_id: str | None = None, note: str = "") -> dict:
    service.deliver(db, deal_id, milestone_id, user_id, file_hashes, seal_id, note)
    return deal_status(db, deal_id)


def approve_release(db: Session, deal_id: str, milestone_id: str, user_id: str) -> dict:
    from . import settlement

    settlement.approve_release(db, deal_id, milestone_id, user_id)
    return deal_status(db, deal_id)


def release_on_check(db: Session, deal_id: str, milestone_id: str, user_id: str | None = None) -> dict:
    """Release a delivered milestone whose automatic check passed (user_id=None: system actor)."""
    from . import rules

    rules.release_on_check(db, deal_id, milestone_id, user_id)
    return deal_status(db, deal_id)


def refund_milestone(db: Session, deal_id: str, milestone_id: str, reason: str = "check_failed") -> dict:
    """System refund of an unreleased milestone (e.g. an orchestrator's failed check). Buyer gets it all back."""
    from . import payout, rules
    from .settlement import SETTLED

    deal = payout.lock_deal(db, service.get_deal(db, deal_id).id)
    ms = service.get_milestone(db, deal, milestone_id)
    if ms.state not in SETTLED and ms.state not in ("releasing", "payout_failed"):
        if deal.state not in ("funded", "in_progress"):
            from agora.core.errors import Conflict

            raise Conflict(f"deal is {deal.state}")
        rules._settle(db, deal, ms, None, "timeout_refund")
        service.record(db, deal, None, "refund_reason", None, milestone_id=ms.id, reason=reason[:64])
    return deal_status(db, deal_id)


def record_score(db: Session, deal_id: str, milestone_id: str, score: float, source: str) -> dict:
    from . import rules

    return rules.record_score(db, deal_id, milestone_id, score, source)


def record_referee_result(db: Session, deal_id: str, milestone_id: str, result: dict) -> dict:
    """Feed a referee.api.run_check(...) result (origin="escrow", origin_ref=milestone_id) to a referee_check milestone."""
    from . import rules

    return rules.record_referee_result(db, deal_id, milestone_id, result)


def tick(db: Session, now=None) -> list[dict]:
    """Apply review-window and delivery-deadline time-outs (idempotent)."""
    from . import rules

    return rules.tick(db, now)


def delete_user_data(db: Session, user_id: str) -> None:
    """user.deleted: deal records are financial records kept for audit; scrub free text the user wrote."""
    from .models import EscrowDispute

    for d in db.execute(select(EscrowDispute).where(EscrowDispute.opened_by == user_id)).scalars():
        d.statement = "[deleted]"
    for d in db.execute(select(EscrowDeal).where(EscrowDeal.created_by == user_id)).scalars():
        d.description = "[deleted]" if d.description else d.description
    db.flush()
