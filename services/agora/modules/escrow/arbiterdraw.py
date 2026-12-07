"""Arbiter draw and evidence pack.

Draw (locked design): the system proposes three verified experts with matching expertise and no detectable ties;
each side strikes one; the remaining candidate is nominated (and must still accept). Evidence pack: everything a
card chargeback response needs, produced from the Deal Card and the audit trail.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict

from .models import EscrowEvent


def propose_candidates(db: Session, deal_id: str, user_id: str, limit: int = 3) -> list[str]:
    from .dealcard import conflicts
    from .service import _expect, get_deal, record, require_role

    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    _expect(deal, "draft", "proposed")
    card = (deal.meta or {}).get("card") or {}
    text = " ".join([*card.get("expertise", []), card.get("deliverable", ""), deal.title]).strip()
    try:
        from agora.modules.matching import api as matching

        people = matching.search_people(db, text, exclude_user_ids=[deal.buyer_id, deal.seller_id], limit=30)
    except ImportError as exc:
        raise Conflict("expert search is unavailable; name an arbiter directly") from exc
    picks = [p["user_id"] for p in people if not conflicts(db, deal, p["user_id"])][:limit]
    if len(picks) < limit:
        raise Conflict("not enough arm's-length experts found; name an arbiter directly")
    deal.meta = {**deal.meta, "arbiter_draw": {"candidates": picks, "struck": {}}}
    record(db, deal, user_id, "arbiter_draw_proposed", None, candidates=picks)
    return picks


def strike(db: Session, deal_id: str, user_id: str, candidate_id: str) -> dict[str, Any]:
    from .dealcard import nominate_arbiter
    from .service import get_deal, require_role

    deal = get_deal(db, deal_id)
    role = require_role(db, deal, user_id)
    draw = (deal.meta or {}).get("arbiter_draw")
    if not draw:
        raise Conflict("no arbiter draw in progress")
    struck = dict(draw["struck"])
    if role in struck:
        raise Conflict("you already struck a candidate")
    if candidate_id not in draw["candidates"] or candidate_id in struck.values():
        raise BadRequest("not an available candidate")
    struck[role] = candidate_id
    deal.meta = {**deal.meta, "arbiter_draw": {**draw, "struck": struck}}
    remaining = [c for c in draw["candidates"] if c not in struck.values()]
    if len(struck) == 2:
        nominate_arbiter(db, deal_id, user_id, remaining[0])
    return {"candidates": draw["candidates"], "struck": struck, "remaining": remaining}


def evidence_pack(db: Session, deal_id: str, user_id: str) -> dict[str, Any]:
    """For a card chargeback: terms both signed, deliveries (hashes, seals), checks, approvals, timestamps."""
    from .dealcard import build_card

    card = build_card(db, deal_id, user_id)
    audit = [{"action": e.action, "from": e.from_state, "to": e.to_state, "actor_id": e.actor_id,
              "at": e.created_at.isoformat() if e.created_at else None, "data": e.data}
             for e in db.execute(select(EscrowEvent).where(EscrowEvent.deal_id == deal_id)
                                 .order_by(EscrowEvent.created_at)).scalars()]
    return {"deal_card": card, "audit_trail": audit,
            "deliveries": [{"milestone_id": m["id"], "condition": m["condition"], "state": m["state"],
                            "evidence": {k: v for k, v in (m["evidence"] or {}).items() if k != "note"}}
                           for m in card["milestones"]],
            "notice": "Generated from Agora's audit trail for submission to the card processor. Not legal advice."}
