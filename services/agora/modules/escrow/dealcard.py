"""The Deal Card (terms on one object) and the named arbiter.

The arbiter is chosen before funding, must have no detectable ties to either side, accepts the role before the
deal can be funded, and can only do three things: pay the seller, refund the buyer, or split (basis points).
Funds can only ever go back to the buyer or to the seller (minus the platform fee): see `ARBITER_OUTCOMES` and
`decide`, which accepts nothing else.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow

from . import bitcoin, compliance, money
from .models import EscrowDeal, EscrowDispute

log = logging.getLogger("agora.escrow")

ARBITER_OUTCOMES = frozenset({"pay_seller", "refund_buyer", "split"})
CARD_KEYS = ("deliverable", "check", "licence", "review_window_hours", "delivery_deadline", "grace_hours",
             "expertise", "banned_items_ack")
PAYMENT_LABELS = {
    "card": "Payment on acceptance: the payment processor holds the money in the seller's own connected account; "
            "Agora only controls when it is paid out. This is not escrow.",
    "crypto": "Three-key Bitcoin wallet: buyer, seller and the named arbiter each hold one key; any two move the "
              "money. Agora holds no key and cannot recover a lost key.",
}


# --- card terms ------------------------------------------------------------------------------------
def normalize_card(card: dict[str, Any]) -> dict[str, Any]:
    unknown = set(card) - set(CARD_KEYS)
    if unknown:
        raise BadRequest(f"unknown deal card fields: {sorted(unknown)}")
    cfg = compliance.get_config()
    lic = card.get("licence") or {}
    if isinstance(lic, str):
        lic = {"terms": lic}
    ids = [str(i) for i in (lic.get("ipregistry_record_ids") or [])]
    out = {
        "deliverable": str(card.get("deliverable", ""))[:2000],
        "check": card.get("check") or {"kind": "buyer_accepts"},
        "licence": {"terms": str(lic.get("terms", ""))[:4000], "ipregistry_record_ids": ids[:20]},
        "review_window_hours": int(card.get("review_window_hours") or cfg.default_review_window_hours),
        "delivery_deadline": None,
        "grace_hours": int(card.get("grace_hours") if card.get("grace_hours") is not None else cfg.default_grace_hours),
        "expertise": [str(x) for x in (card.get("expertise") or [])][:10],
    }
    if not isinstance(out["check"], dict):
        out["check"] = {"kind": str(out["check"])[:200]}
    if out["review_window_hours"] <= 0 or out["grace_hours"] < 0:
        raise BadRequest("review window must be positive and grace non-negative")
    if card.get("delivery_deadline"):
        dl = card["delivery_deadline"]
        dt = dl if isinstance(dl, datetime) else datetime.fromisoformat(str(dl))
        out["delivery_deadline"] = (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).isoformat()
    return out


def update_card(db: Session, deal_id: str, user_id: str, card: dict[str, Any]) -> EscrowDeal:
    from .service import _expect, get_deal, record, require_role

    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    _expect(deal, "draft")  # terms are fixed once proposed; both sides sign exactly what they see
    deal.meta = {**(deal.meta or {}), "card": normalize_card({**_card(deal), **card})}
    record(db, deal, user_id, "card_updated", None)
    return deal


def _card(deal: EscrowDeal) -> dict[str, Any]:
    return dict((deal.meta or {}).get("card") or {})


class AgentNeedsHuman(Forbidden):
    """Refused, and passport queued an approval for the owner. The route must answer 403 WITHOUT rolling back,
    or the owner would never see the request (nothing else has been written at that point)."""

    def __init__(self, approval_id: str):
        super().__init__("this agent's spending allowance does not cover this deal; a human must approve")
        self.approval_id = approval_id


def _passport_agent_id(db: Session, agent_id: str) -> str:
    """Escrow knows the acting agent by its User id (the principal); passport's allowance is keyed by the agent id.
    Map one to the other through the owner's agents. Unmapped ids pass through unchanged, and passport denies them."""
    from agora.core.models import User

    user = db.get(User, agent_id)
    owner_id = getattr(user, "owner_user_id", None) if user is not None and user.is_agent else None
    if not owner_id:
        return agent_id
    try:
        from agora.modules.byoagent import api as byoagent

        mine = [a["agent_id"] for a in byoagent.agents_of(db, owner_id) if a.get("user_id") == agent_id]
    except (ImportError, AttributeError):
        return agent_id
    return mine[0] if len(mine) == 1 else agent_id


def authorize_agent(db: Session, agent_id: str, amount_minor: int, currency: str, purpose: str,
                    counterparty_id: str | None = None) -> None:
    """Agent-initiated deals must pass passport.api.authorize_spend; without that module a human must act."""
    try:
        from agora.modules.passport import api as passport

        fn = passport.authorize_spend
    except (ImportError, AttributeError) as exc:
        raise Forbidden("an AI agent cannot open a paid deal on its own; a human must approve") from exc
    res = fn(db, _passport_agent_id(db, agent_id), amount_minor, f"escrow:{purpose}:{currency}", counterparty_id)
    allowed = res.get("allowed") if isinstance(res, dict) else bool(res)
    if not allowed and isinstance(res, dict) and res.get("needs_human") and res.get("approval_id"):
        raise AgentNeedsHuman(str(res["approval_id"]))
    if not allowed:
        raise Forbidden("this agent's spending allowance does not cover this deal; a human must approve")


# --- arbiter ---------------------------------------------------------------------------------------
def _groups_of(db: Session, user_id: str) -> set[str]:
    from agora.core.models import GroupMember

    return set(db.execute(select(GroupMember.group_id).where(GroupMember.user_id == user_id)).scalars())


def conflicts(db: Session, deal: EscrowDeal, arbiter_id: str) -> list[str]:
    """Detectable ties between a candidate arbiter and either side. Empty list = arm's length (as far as we see)."""
    parties = [p for p in (deal.buyer_id, deal.seller_id) if p]
    out: list[str] = []
    if arbiter_id in parties or arbiter_id == deal.created_by:
        return ["is a party to the deal"]
    try:
        from agora.modules.moderation import api as moderation

        if any(moderation.is_blocked(db, arbiter_id, p) for p in parties):
            out.append("blocked relationship with a party")
    except ImportError:
        pass
    try:
        from agora.modules.requests import api as requests_api

        if any(requests_api.are_connected(db, arbiter_id, p) for p in parties):
            out.append("connected to a party")
    except ImportError:
        pass
    mine = _groups_of(db, arbiter_id)
    theirs = set().union(*(_groups_of(db, p) for p in parties)) | ({deal.buyer_group_id} - {None})
    if mine & theirs:
        out.append("shares a group with a party")
    try:
        from agora.modules.integrations import api as integrations

        keys = set(integrations.coauthor_keys(db, arbiter_id) or set())
        if keys and any(keys & set(integrations.coauthor_keys(db, p) or set()) for p in parties):
            out.append("shares co-authors with a party")
    except ImportError:
        pass
    return out


def expertise_ok(db: Session, deal: EscrowDeal, arbiter_id: str) -> bool | None:
    """True/False when the card names required expertise and matching can tell; None when unverifiable."""
    need = {e.lower() for e in _card(deal).get("expertise", [])}
    if not need:
        return None
    try:
        from agora.modules.matching import api as matching

        have = {f.lower() for f in matching.fields_of(db, arbiter_id)}
    except ImportError:
        return None
    return bool(need & have)


def nominate_arbiter(db: Session, deal_id: str, user_id: str, arbiter_id: str) -> EscrowDeal:
    from .service import _expect, _notify, get_deal, record, require_role

    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    _expect(deal, "draft", "proposed")
    ties = conflicts(db, deal, arbiter_id)
    if ties:
        raise BadRequest("this arbiter is not at arm's length: " + "; ".join(ties))
    if expertise_ok(db, deal, arbiter_id) is False:
        raise BadRequest("this arbiter does not have the expertise named on the deal card")
    deal.arbiter_id = arbiter_id  # indexed lookup for arbiter_deal_ids (audit M4)
    deal.meta = {**(deal.meta or {}), "arbiter": {"user_id": arbiter_id, "status": "nominated",
                                                  "nominated_by": user_id, "pubkey": None}}
    # a new arbiter changes the terms: both sides sign again
    deal.buyer_signed_at = deal.seller_signed_at = None
    record(db, deal, user_id, "arbiter_nominated", None, arbiter_id=arbiter_id)
    _notify(db, arbiter_id, "escrow_arbiter_nominated", "You were named arbiter on a deal", deal)
    return deal


def arbiter_of(deal: EscrowDeal) -> dict[str, Any] | None:
    return (deal.meta or {}).get("arbiter")


def require_arbiter(deal: EscrowDeal, user_id: str, accepted: bool = True) -> dict[str, Any]:
    arb = arbiter_of(deal)
    if not arb or arb.get("user_id") != user_id:
        raise NotFound("deal not found")
    if accepted and arb.get("status") != "accepted":
        raise Conflict("the arbiter has not accepted the role")
    return arb


def respond_arbiter(db: Session, deal_id: str, user_id: str, accept: bool, pubkey: str | None = None) -> EscrowDeal:
    from .service import _expect, get_deal, record, refresh_address

    deal = get_deal(db, deal_id)
    arb = require_arbiter(deal, user_id, accepted=False)
    if arb["status"] == "accepted" and accept:
        return deal
    _expect(deal, "draft", "proposed", "accepted")  # never after funding
    if not accept:
        deal.meta = {**deal.meta, "arbiter": {**arb, "status": "declined"}}
        record(db, deal, user_id, "arbiter_declined", None)
        return deal
    ties = conflicts(db, deal, user_id)
    if ties:
        raise Conflict("ties to a party were detected: " + "; ".join(ties))
    key = None
    if deal.rail == "crypto" and (deal.meta or {}).get("key_mode") == "arbiter":
        if not pubkey:
            raise BadRequest("the arbiter must register a public key from their own wallet")
        try:
            key = bitcoin.validate_pubkey(pubkey).hex()
        except bitcoin.InvalidKey as exc:
            raise BadRequest(str(exc)) from exc
        if key in {deal.buyer_pubkey, deal.seller_pubkey}:
            raise BadRequest("each party must use a distinct key")
    deal.meta = {**deal.meta, "arbiter": {**arb, "status": "accepted", "pubkey": key,
                                          "accepted_at": utcnow().isoformat()}}
    refresh_address(deal)
    record(db, deal, user_id, "arbiter_accepted", None)
    return deal


def outcome_to_bps(outcome: str, buyer_bps: int | None = None) -> dict[str, int]:
    """The ONLY decisions an arbiter can make. Anything else is refused."""
    if outcome not in ARBITER_OUTCOMES:
        raise BadRequest("an arbiter can only pay the seller, refund the buyer, or split")
    if outcome == "pay_seller":
        return {"buyer_bps": 0, "seller_bps": money.BPS}
    if outcome == "refund_buyer":
        return {"buyer_bps": money.BPS, "seller_bps": 0}
    if buyer_bps is None or not 0 <= int(buyer_bps) <= money.BPS:
        raise BadRequest("a split needs buyer_bps within 0..10000")
    return {"buyer_bps": int(buyer_bps), "seller_bps": money.BPS - int(buyer_bps)}


def decide(db: Session, deal_id: str, user_id: str, outcome: str, buyer_bps: int | None = None) -> dict:
    """Arbiter ruling on a disputed deal: whether the deliverable met the written check. Money goes only to the
    buyer (refund to the original payment / multisig output) or the seller (connected account / output)."""
    from .service import get_deal
    from .settlement import apply_resolution

    deal = get_deal(db, deal_id)
    require_arbiter(deal, user_id)
    split = outcome_to_bps(outcome, buyer_bps)
    if deal.state != "disputed" or not deal.dispute_id:
        raise Conflict("the arbiter decides only on a disputed deal")
    d = db.get(EscrowDispute, deal.dispute_id)
    if d is not None and d.status != "open":
        raise Conflict(f"this dispute is already {d.status}")
    if d is not None:
        d.status, d.resolution = "resolved", {**split, "outcome": outcome, "by": "arbiter"}
    return apply_resolution(db, deal.dispute_id, split, actor=user_id)


# --- the card object -------------------------------------------------------------------------------
def viewer_role(db: Session, deal: EscrowDeal, user_id: str) -> str:
    from .service import role_of

    role = role_of(db, deal, user_id)
    if role:
        return role
    arb = arbiter_of(deal)
    if arb and arb.get("user_id") == user_id and arb.get("status") in ("nominated", "accepted"):
        return "arbiter"
    raise NotFound("deal not found")


def _persona(db: Session, user_id: str | None) -> dict | None:
    if not user_id:
        return None
    try:
        from agora.modules.profile import api as profile

        fn = getattr(profile, "persona_for", None)
        return fn(db, user_id) if fn else {"user_id": user_id}
    except Exception:  # noqa: BLE001 - the card still renders without a persona
        return {"user_id": user_id}


def _licence_records(db: Session, ids: list[str], viewer_id: str) -> list[dict]:
    out = []
    try:
        from agora.modules.ipregistry import api as ipregistry
    except ImportError:
        return [{"record_id": i, "found": None} for i in ids]
    for rid in ids:
        rec = ipregistry.get_record(db, rid, viewer_id)
        out.append({"record_id": rid, "found": rec is not None,
                    "title": (rec or {}).get("title"), "license": (rec or {}).get("license"),
                    "sha256": (rec or {}).get("sha256")})
    return out


def build_card(db: Session, deal_id: str, viewer_id: str) -> dict[str, Any]:
    from . import api
    from .service import get_deal

    deal = get_deal(db, deal_id)
    role = viewer_role(db, deal, viewer_id)
    status = api.deal_status(db, deal_id)
    card = (deal.meta or {}).get("card") or normalize_card({})
    arb = arbiter_of(deal)
    return {
        "deal_id": deal.id, "state": deal.state, "your_role": role, "title": deal.title,
        "description": deal.description, "purpose": deal.purpose,
        "parties": {"buyer": _persona(db, deal.buyer_id), "buyer_group_id": deal.buyer_group_id,
                    "seller": _persona(db, deal.seller_id),
                    "signed": {"buyer": deal.buyer_signed_at is not None, "seller": deal.seller_signed_at is not None}},
        "deliverable": card.get("deliverable"), "check": card.get("check"),
        "price": {"total_minor": deal.total_minor, "currency": deal.currency, "fee_bps": deal.fee_bps,
                  "fee_note": "Agora's fee is invoiced separately from the deal money."},
        "milestones": status["milestones"],
        "licence": {**card.get("licence", {}),
                    "records": _licence_records(db, card.get("licence", {}).get("ipregistry_record_ids", []),
                                                viewer_id),
                    "note": "Licence terms travel with the item's fingerprint. Agora records claims; it does not "
                            "decide who owns anything."},
        "arbiter": ({"user_id": arb["user_id"], "status": arb["status"], "persona": _persona(db, arb["user_id"]),
                     "powers": sorted(ARBITER_OUTCOMES)} if arb else None),
        "disputes_fallback": None if arb else "governance dispute ladder (mediation, then arbitration)",
        "release_rules": {
            "two_signatures": "buyer approval of a delivered milestone (seller delivered = seller's signature)",
            "passed_check": "automatic checks (hash_match, seal_unsealed, referee_check, score_threshold) release "
                            "on pass",
            "review_window_hours": card.get("review_window_hours"),
            "delivery_deadline": card.get("delivery_deadline"), "grace_hours": card.get("grace_hours"),
            "timeouts": "buyer silent through the review window -> paid to seller; seller misses the deadline "
                        "plus grace -> refunded to buyer",
        },
        "payment": {"rail": deal.rail, "label": PAYMENT_LABELS.get(deal.rail, ""),
                    "key_mode": (deal.meta or {}).get("key_mode"), "address": deal.address},
        "initiated_by_agent": (deal.meta or {}).get("initiated_by_agent"),
        "notices": ["Agora never holds or controls deal money.", "Not legal, tax or financial advice.",
                    ("Banned: personal data without a legal basis, human-subject data without ethics approval, "
                    "export-controlled items, hazardous know-how.")],
    }
