"""Group-funded deals: the group's vote authorises funding ONE deal on exact terms (Kimi audit C2).

A passed governance proposal funds a deal only when:
- its action is `escrow_fund` (charter, admission and `custom` votes never move money);
- it belongs to the deal's buyer group;
- its payload equals `funding_terms(deal)` exactly: deal id, group, seller (the recipient), amount, currency, fee,
  milestone amounts and a digest of every agreed term (Deal Card + milestone conditions);
- it has not funded another deal (`escrow_deals.group_vote_id` is unique; checked again here).
Votes passed before this rule existed are generic and never become authorisation retroactively.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden

from .models import EscrowDeal

ACTION = "escrow_fund"


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def funding_terms(db: Session, deal: EscrowDeal) -> dict[str, Any]:
    """The exact payload a group must vote on to fund `deal`."""
    from .service import milestones

    ms = milestones(db, deal.id)
    agreed = {"card": (deal.meta or {}).get("card") or {}, "title": deal.title, "purpose": deal.purpose,
              "rail": deal.rail, "milestones": [{"amount_minor": m.amount_minor, "description": m.description,
                                                 "condition": m.condition, "params": m.condition_params or {},
                                                 "deadline": m.deadline.isoformat() if m.deadline else None}
                                                for m in ms]}
    return {"kind": ACTION, "deal_id": deal.id, "group_id": deal.buyer_group_id, "seller_id": deal.seller_id,
            "amount_minor": int(deal.total_minor), "currency": deal.currency, "fee_bps": int(deal.fee_bps),
            "milestone_amounts": [int(m.amount_minor) for m in ms],
            "terms_digest": hashlib.sha256(_canon(agreed).encode()).hexdigest()}


def _governance() -> Any:
    from agora.modules.governance import api as governance

    return governance


def propose_vote(db: Session, deal_id: str, user_id: str) -> dict[str, Any]:
    """A buyer-group admin opens the group's `escrow_fund` vote with the deal's exact terms."""
    from .service import get_deal, record, require_role

    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "buyer")
    if not deal.buyer_group_id:
        raise BadRequest("only a group-funded deal needs a group vote")
    if deal.state not in ("proposed", "accepted"):
        raise Conflict(f"deal is {deal.state}; propose the funding vote once the terms are proposed or accepted")
    try:
        governance = _governance()
    except ImportError as exc:
        raise Conflict("group votes are not available") from exc
    governance.register_action(ACTION, on_vote_passed)  # idempotent; also registered at startup (handlers.py)
    prop = governance.propose(db, deal.buyer_group_id, user_id, ACTION, funding_terms(db, deal),
                              f"Fund escrow deal: {deal.title}"[:300])
    record(db, deal, user_id, "funding_vote_proposed", None, vote_id=prop.get("id"))
    return prop


def check_vote(db: Session, deal: EscrowDeal, vote_id: str | None) -> None:
    """Raise Forbidden unless `vote_id` is a passed, unused `escrow_fund` vote of the buyer group on these terms."""
    if not vote_id:
        raise Forbidden("spending from the group wallet needs a passed governance vote")
    try:
        res = _governance().vote_result(db, vote_id)
    except ImportError as exc:
        raise Forbidden("spending from the group wallet needs a passed governance vote") from exc
    except Exception as exc:
        raise Forbidden("spending from the group wallet needs a passed governance vote") from exc
    if not res.get("passed") or res.get("group_id") != deal.buyer_group_id:
        raise Forbidden("spending from the group wallet needs a passed governance vote")
    if res.get("action") != ACTION:
        raise Forbidden("this vote did not authorise funding an escrow deal (needs an escrow_fund vote)")
    if _canon(res.get("payload")) != _canon(funding_terms(db, deal)):
        raise Forbidden("this vote authorised different terms (deal, amount, currency, seller or terms differ)")
    used = db.execute(select(EscrowDeal.id).where(EscrowDeal.group_vote_id == vote_id,
                                                  EscrowDeal.id != deal.id)).first()
    if used is not None:
        raise Forbidden("this vote already funded another deal")


def on_vote_passed(db: Session, proposal: dict[str, Any]) -> dict[str, Any]:
    """Governance handler for `escrow_fund`: no automatic money movement; a group admin funds with the vote id."""
    return {"deal_id": (proposal.get("payload") or {}).get("deal_id"),
            "note": "approved; a group admin can now fund this deal with this vote"}
