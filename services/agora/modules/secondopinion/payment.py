"""Payment on acceptance. Agora never holds funds: paid answers become an escrow deal (sandbox rail only)."""
from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from .models import Escalation

log = logging.getLogger("agora.secondopinion")
PAID_FLAG = "AGORA_FLAG_SECONDOPINION_PAID"


def paid_enabled() -> bool:
    return os.environ.get(PAID_FLAG, "0") == "1"


def authorize_agent_spend(db: Session, esc: Escalation) -> bool:
    """True only if the agent's passport allowance covers the price. Missing module or any error -> False (human approves)."""
    if not esc.agent_id:
        return False
    try:
        from agora.modules.passport import api as passport  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return False
    fn = getattr(passport, "authorize_spend", None)
    if fn is None:
        return False
    try:
        res = fn(db, esc.agent_id, esc.price_minor, "secondopinion", esc.claimed_by)
    except Exception:
        log.exception("passport.authorize_spend failed")
        return False
    if isinstance(res, dict):
        return bool(res.get("allowed") or res.get("authorized") or res.get("ok"))
    return bool(res)


def create_deal(db: Session, esc: Escalation) -> str | None:
    """Draft escrow deal: requester buys, expert sells, one both_sign_off milestone. Returns the deal id or None."""
    try:
        from agora.modules.escrow import api as escrow
    except Exception:  # noqa: BLE001
        return None
    deal = escrow.create_deal(
        db, created_by=esc.requester_id, seller_id=esc.claimed_by or "", buyer_id=esc.requester_id,
        title=f"Second Opinion answer {esc.id[:8]}",
        milestones=[{"amount_minor": esc.price_minor, "description": "Expert answer, released when the requester accepts it",
                     "condition": "both_sign_off", "params": {}}],
        description="Paid on acceptance. Agora does not hold the funds.", purpose="other", currency=esc.currency, rail="card",
        **_card_kw(escrow, esc),
    )
    return deal["id"]


def deal_info(db: Session, deal_id: str | None) -> dict[str, Any] | None:
    if not deal_id:
        return None
    try:
        from agora.modules.escrow import api as escrow

        d = escrow.deal_status(db, deal_id)
    except Exception:  # noqa: BLE001
        return {"deal_id": deal_id, "state": "unknown"}
    mid = d["milestones"][0]["id"] if d.get("milestones") else None
    return {"deal_id": deal_id, "state": d["state"], "milestone_id": mid, "total_minor": d["total_minor"],
            "currency": d["currency"]}


def is_funded(db: Session, deal_id: str | None) -> bool:
    info = deal_info(db, deal_id)
    return bool(info and info["state"] in ("funded", "in_progress", "released", "closed", "disputed"))


def release_steps(db: Session, esc: Escalation) -> dict[str, Any]:
    """What the clients must call on escrow to release (escrow.api has no release function yet)."""
    info = deal_info(db, esc.deal_id) or {}
    mid = info.get("milestone_id")
    return {"deal": info, "release": f"/v1/escrow/deals/{esc.deal_id}/milestones/{mid}/approve",
            "dispute": f"/v1/escrow/deals/{esc.deal_id}/dispute"}


def _card_kw(escrow: Any, esc: Escalation) -> dict[str, Any]:
    """Deal Card terms, only if this escrow version accepts them."""
    import inspect

    if "card" not in inspect.signature(escrow.create_deal).parameters:
        return {}
    return {"card": {"deliverable": "A written expert answer to a Second Opinion question",
                     "check": "The requester accepts the answer (silence for the review window counts as acceptance)",
                     "review_window_hours": 72, "expertise": "verified by publication record"}}


def _milestone(db: Session, esc: Escalation) -> str | None:
    info = deal_info(db, esc.deal_id) or {}
    return info.get("milestone_id")


def deliver_if_funded(db: Session, esc: Escalation) -> bool:
    """Mark the answer as delivered on the deal (starts escrow's own review window). No-op unless funded."""
    if not esc.deal_id or not esc.claimed_by or not is_funded(db, esc.deal_id):
        return False
    try:
        from agora.modules.escrow import api as escrow

        escrow.deliver(db, esc.deal_id, _milestone(db, esc), esc.claimed_by, note="Second Opinion answer submitted")
        return True
    except Exception:
        log.exception("escrow deliver failed")
        return False


def try_release(db: Session, esc: Escalation) -> bool:
    """On acceptance: deliver (if not yet) and approve the milestone as the buyer. False -> client finishes in escrow."""
    if not is_funded(db, esc.deal_id):
        return False
    try:
        from agora.modules.escrow import api as escrow

        if not hasattr(escrow, "approve_release"):
            return False
        deliver_if_funded(db, esc)
        escrow.approve_release(db, esc.deal_id, _milestone(db, esc), esc.requester_id)
        return True
    except Exception:
        log.exception("escrow release failed")
        return False
