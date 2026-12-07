"""Deal lifecycle: create, propose, sign, fund, deliver, cancel. Settlement lives in settlement.py.

State machine (deal): draft -> proposed -> accepted -> funded -> in_progress -> released -> closed
                      (funded|in_progress) -> disputed -> closed (refunded/split by resolution)
                      (draft|proposed|accepted) -> cancelled
Every transition checks who is acting and is idempotent (same idem key, or already in the target state).
"""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import new_id, utcnow

from . import bitcoin, compliance
from .models import EscrowDeal, EscrowEvent, EscrowMilestone
from .providers import get_card_provider, get_chain_watcher

log = logging.getLogger("agora.escrow")

PURPOSES = ("analysis", "dataset", "hire", "replication_bounty", "workspace", "other")
CONDITIONS = ("hash_match", "seal_unsealed", "both_sign_off", "deadline", "referee_check", "score_threshold")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


# --- helpers ---------------------------------------------------------------------------------------
def get_deal(db: Session, deal_id: str) -> EscrowDeal:
    deal = db.get(EscrowDeal, deal_id)
    if deal is None:
        raise NotFound("deal not found")
    return deal


def milestones(db: Session, deal_id: str) -> list[EscrowMilestone]:
    return list(db.execute(select(EscrowMilestone).where(EscrowMilestone.deal_id == deal_id)
                           .order_by(EscrowMilestone.position)).scalars())


def get_milestone(db: Session, deal: EscrowDeal, milestone_id: str) -> EscrowMilestone:
    ms = db.get(EscrowMilestone, milestone_id)
    if ms is None or ms.deal_id != deal.id:
        raise NotFound("milestone not found")
    return ms


def _is_group_admin(db: Session, group_id: str | None, user_id: str) -> bool:
    if not group_id:
        return False
    from agora.core.models import GroupMember

    row = db.execute(select(GroupMember).where(GroupMember.group_id == group_id,
                                               GroupMember.user_id == user_id)).scalar_one_or_none()
    return row is not None and getattr(row, "role", "") in ("admin", "owner")


def role_of(db: Session, deal: EscrowDeal, user_id: str) -> str | None:
    if user_id == deal.seller_id:
        return "seller"
    if user_id == deal.buyer_id or _is_group_admin(db, deal.buyer_group_id, user_id):
        return "buyer"
    return None


def require_role(db: Session, deal: EscrowDeal, user_id: str, *roles: str) -> str:
    role = role_of(db, deal, user_id)
    if role is None:
        raise NotFound("deal not found")  # no IDOR: outsiders cannot learn the deal exists
    if roles and role not in roles:
        raise Forbidden(f"only the {' or '.join(roles)} can do this")
    return role


def arbiter_deal_ids(db: Session, user_id: str) -> list[str]:
    """Deals that currently name `user_id` as arbiter (nominated or accepted), newest nomination first."""
    rows = db.execute(select(EscrowEvent.deal_id, EscrowEvent.data).where(EscrowEvent.action == "arbiter_nominated")
                      .order_by(EscrowEvent.created_at.desc())).all()
    out: list[str] = []
    for deal_id, data in rows:
        if (data or {}).get("arbiter_id") != user_id or deal_id in out:
            continue
        arb = (get_deal(db, deal_id).meta or {}).get("arbiter") or {}
        if arb.get("user_id") == user_id and arb.get("status") in ("nominated", "accepted"):
            out.append(deal_id)
    return out


def already_done(db: Session, deal_id: str, idem_key: str | None) -> bool:
    if not idem_key:
        return False
    return db.execute(select(EscrowEvent.id).where(EscrowEvent.deal_id == deal_id,
                                                   EscrowEvent.idem_key == idem_key)).first() is not None


def record(db: Session, deal: EscrowDeal, actor: str | None, action: str, to_state: str | None = None,
           idem_key: str | None = None, **data: Any) -> None:
    before = deal.state
    if to_state:
        deal.state = to_state
    db.add(EscrowEvent(deal_id=deal.id, actor_id=actor, action=action, from_state=before,
                       to_state=deal.state, idem_key=idem_key, data=data))
    db.flush()
    events.publish(db, f"escrow.{action}", {"deal_id": deal.id, "state": deal.state, "actor_id": actor,
                                            "buyer_id": deal.buyer_id, "seller_id": deal.seller_id})


def _expect(deal: EscrowDeal, *states: str) -> None:
    if deal.state not in states:
        raise Conflict(f"deal is {deal.state}; expected {' or '.join(states)}")


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation
    except ImportError:
        return False
    return bool(moderation.is_blocked(db, a, b))


def _node_network() -> str | None:
    """The network of the configured Bitcoin node (AGORA_ESCROW_BTC_NETWORK) when the real chain provider is on:
    crypto deals default to it and may not use another one. None with the fake chain (dev/tests: regtest)."""
    from agora.core.config import get_settings

    s = get_settings()
    return s.escrow_btc_network if s.escrow_chain_provider.strip().lower() == "bitcoin_core" else None


def _parse_deadline(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# --- create / edit ---------------------------------------------------------------------------------
def create_deal(db: Session, created_by: str, seller_id: str, title: str, milestones_in: list[dict],
                buyer_id: str | None = None, buyer_group_id: str | None = None, description: str = "",
                purpose: str = "other", currency: str = "USD", rail: str = "card",
                fee_bps: int | None = None, network: str | None = None, card: dict | None = None,
                arbiter_id: str | None = None, agent_id: str | None = None) -> EscrowDeal:
    """`card`: Deal Card terms (see dealcard.normalize_card). `arbiter_id`: named arbiter (must accept before
    funding). `agent_id`: set when an AI agent initiates the deal; it must pass passport.api.authorize_spend."""
    cfg = compliance.get_config()
    if purpose not in PURPOSES:
        raise BadRequest(f"purpose must be one of {PURPOSES}")
    if rail not in ("card", "crypto"):
        raise BadRequest("rail must be card or crypto")
    currency = currency.upper()
    if currency not in cfg.currencies or (rail == "crypto") != (currency == "BTC"):
        raise BadRequest("unsupported currency for this rail (crypto deals are in BTC satoshis)")
    if buyer_group_id:
        if not _is_group_admin(db, buyer_group_id, created_by):
            raise Forbidden("only a group admin can create a group-funded deal")
        buyer_id = created_by
    buyer_id = buyer_id or created_by
    if created_by not in (buyer_id, seller_id):
        raise Forbidden("you must be the buyer or the seller")
    if buyer_id == seller_id:
        raise BadRequest("buyer and seller must differ")
    if _blocked(db, buyer_id, seller_id):
        raise Forbidden("you cannot make a deal with this person")
    if not milestones_in:
        raise BadRequest("at least one milestone is required")
    fee = cfg.fee_bps if fee_bps is None else int(fee_bps)
    if not 0 <= fee <= 10_000:
        raise BadRequest("fee_bps must be within 0..10000")
    total = 0
    for m in milestones_in:
        amt = int(m.get("amount_minor", 0))
        if amt <= 0:
            raise BadRequest("milestone amounts must be positive integers (minor units)")
        if m.get("condition", "both_sign_off") not in CONDITIONS:
            raise BadRequest(f"condition must be one of {CONDITIONS}")
        if m.get("condition") == "hash_match" and not HEX64.match(str(m.get("params", {}).get("sha256", ""))):
            raise BadRequest("hash_match needs params.sha256 (64 lowercase hex chars)")
        if m.get("condition") == "seal_unsealed" and not m.get("params", {}).get("seal_id"):
            raise BadRequest("seal_unsealed needs params.seal_id")
        if m.get("condition") == "deadline" and not m.get("deadline"):
            raise BadRequest("deadline condition needs a deadline")
        if m.get("condition") == "referee_check" and not m.get("params", {}).get("check"):
            raise BadRequest("referee_check needs params.check (the agreed check spec)")
        if m.get("condition") == "score_threshold" and not isinstance(m.get("params", {}).get("threshold"),
                                                                       (int, float)):
            raise BadRequest("score_threshold needs a numeric params.threshold")
        total += amt
    deal = EscrowDeal(id=new_id("deal"), created_by=created_by, buyer_id=buyer_id, buyer_group_id=buyer_group_id,
                      seller_id=seller_id, title=title[:200], description=description, purpose=purpose,
                      rail=rail, currency=currency, total_minor=total, fee_bps=fee, state="draft")
    from . import dealcard

    meta: dict[str, Any] = {"card": dealcard.normalize_card(card or {})}
    if agent_id:
        dealcard.authorize_agent(db, agent_id, total, currency, purpose, seller_id if agent_id != seller_id else buyer_id)
        meta["initiated_by_agent"] = agent_id
    if rail == "crypto":
        deal.network = network or _node_network() or cfg.default_network
        if deal.network not in cfg.networks:
            raise BadRequest("unknown network")
        if _node_network() and deal.network != _node_network():
            raise BadRequest(f"this server's Bitcoin node runs on {_node_network()}")
        if cfg.legacy_agora_key and not arbiter_id:
            meta["key_mode"] = "legacy_agora"  # LEGACY (off by default): Agora's KMS key is the third key
            deal.agora_key_ref, deal.agora_pubkey = cfg.agora_key_ref, bitcoin.validate_pubkey(cfg.agora_pubkey).hex()
        else:
            meta["key_mode"] = "arbiter"  # buyer, seller, named arbiter; Agora holds no key
    deal.meta = meta
    compliance.check_limits(db, deal)
    db.add(deal)
    db.flush()
    for i, m in enumerate(milestones_in):
        db.add(EscrowMilestone(deal_id=deal.id, position=i, amount_minor=int(m["amount_minor"]),
                               description=str(m.get("description", "")),
                               condition=m.get("condition", "both_sign_off"),
                               condition_params=dict(m.get("params", {})),
                               deadline=_parse_deadline(m.get("deadline"))))
    record(db, deal, created_by, "created", "draft")
    if arbiter_id:
        dealcard.nominate_arbiter(db, deal.id, created_by, arbiter_id)
    return deal


def propose(db: Session, deal_id: str, user_id: str) -> EscrowDeal:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    if deal.state == "proposed":
        return deal
    _expect(deal, "draft")
    if user_id != deal.created_by:
        raise Forbidden("only the creator can propose a draft")
    record(db, deal, user_id, "proposed", "proposed")
    other = deal.seller_id if user_id != deal.seller_id else deal.buyer_id
    _notify(db, other, "escrow_proposed", "New escrow deal proposed", deal)
    return deal


def sign(db: Session, deal_id: str, user_id: str) -> EscrowDeal:
    """Each side signs the terms (route uses require_human). Both signatures -> accepted."""
    deal = get_deal(db, deal_id)
    role = require_role(db, deal, user_id)
    if deal.state == "accepted" or (deal.state == "proposed" and getattr(deal, f"{role}_signed_at")):
        return deal
    _expect(deal, "proposed")
    setattr(deal, f"{role}_signed_at", utcnow())
    record(db, deal, user_id, "signed", None, role=role)
    if deal.buyer_signed_at and deal.seller_signed_at:
        compliance.check_limits(db, deal)
        record(db, deal, user_id, "accepted", "accepted")
    return deal


def set_pubkey(db: Session, deal_id: str, user_id: str, pubkey: str, payout_address: str | None = None) -> EscrowDeal:
    """Buyer and seller each register their own PUBLIC key (from their own wallet), and optionally the address
    their share is paid to (refund address for the buyer, payout address for the seller). Fixed once funded."""
    deal = get_deal(db, deal_id)
    role = require_role(db, deal, user_id)
    if deal.rail != "crypto":
        raise BadRequest("not a crypto deal")
    _expect(deal, "draft", "proposed", "accepted")
    try:
        key = bitcoin.validate_pubkey(pubkey).hex()
    except bitcoin.InvalidKey as exc:
        raise BadRequest(str(exc)) from exc
    if key in {deal.buyer_pubkey, deal.seller_pubkey, third_pubkey(deal)} - {getattr(deal, f"{role}_pubkey"), None}:
        raise BadRequest("each party must use a distinct key")
    if payout_address:
        from .psbt import SpendError, address_script

        try:
            address_script(payout_address, deal.network or "regtest")
        except (SpendError, ImportError, KeyError) as exc:
            raise BadRequest(f"payout address: {exc}") from exc
        meta = dict(deal.meta or {})
        meta["payout_addresses"] = {**(meta.get("payout_addresses") or {}), role: payout_address.strip()}
        deal.meta = meta
    setattr(deal, f"{role}_pubkey", key)
    refresh_address(deal)
    record(db, deal, user_id, "pubkey_set", None, role=role)
    return deal


def onboard_seller(db: Session, deal_id: str, user_id: str, country: str, return_url: str,
                   refresh_url: str) -> dict:
    """Card deals: the seller gets (or reuses) a connected account at the partner, with manual payouts, so the
    buyer's payment lands in the SELLER's balance (payment on acceptance). Returns the hosted onboarding link."""
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "seller")
    if deal.rail != "card":
        raise BadRequest("only card deals use a payment-partner account")
    _expect(deal, "draft", "proposed", "accepted")
    prov = get_card_provider()
    if not hasattr(prov, "onboard_seller"):
        raise Conflict("this payment partner has no seller onboarding")
    known = deal.seller_account or db.execute(
        select(EscrowDeal.seller_account).where(EscrowDeal.seller_id == user_id, EscrowDeal.seller_account.is_not(None),
                                                EscrowDeal.provider == getattr(prov, "name", None)).limit(1)
    ).scalar_one_or_none()
    from agora.core.models import User

    user = db.get(User, user_id)
    out = prov.onboard_seller(user_id, getattr(user, "email", None), country, return_url, refresh_url,
                              f"onboard:{user_id}", account=known)
    deal.seller_account, deal.provider = out["account"], getattr(prov, "name", "card")
    record(db, deal, user_id, "seller_account_set", None)
    return {"deal_id": deal.id, "account": out["account"], "onboarding_url": out.get("onboarding_url")}


def key_mode(deal: EscrowDeal) -> str:
    return (deal.meta or {}).get("key_mode", "legacy_agora" if deal.agora_pubkey else "arbiter")


def third_pubkey(deal: EscrowDeal) -> str | None:
    """The third multisig key: the named arbiter's (default) or Agora's (LEGACY mode only)."""
    if key_mode(deal) == "legacy_agora":
        return deal.agora_pubkey
    arb = (deal.meta or {}).get("arbiter") or {}
    return arb.get("pubkey") if arb.get("status") == "accepted" else None


def refresh_address(deal: EscrowDeal) -> None:
    third = third_pubkey(deal)
    if deal.rail == "crypto" and deal.buyer_pubkey and deal.seller_pubkey and third:
        out = bitcoin.escrow_output([deal.buyer_pubkey, deal.seller_pubkey, third], deal.network or "regtest")
        deal.witness_script, deal.address, deal.descriptor = out["witness_script"], out["address"], out["descriptor"]


def cancel(db: Session, deal_id: str, user_id: str, reason: str = "") -> EscrowDeal:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    if deal.state == "cancelled":
        return deal
    _expect(deal, "draft", "proposed", "accepted")  # never after funding: use a dispute or mutual refund
    record(db, deal, user_id, "cancelled", "cancelled", reason=reason[:500])
    return deal


# --- funding ---------------------------------------------------------------------------------------
def fund(db: Session, deal_id: str, user_id: str, client: str | None = None, idem_key: str | None = None,
         vote_id: str | None = None) -> dict:
    from .killswitch import require_payments_open

    require_payments_open(db)
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "buyer")
    key = idem_key or f"fund:{deal.id}"
    if deal.state in ("funded", "in_progress") or already_done(db, deal.id, key):
        return funding_status(deal)
    _expect(deal, "accepted")
    arb = (deal.meta or {}).get("arbiter")
    if arb and arb.get("status") != "accepted":
        raise Conflict("the named arbiter must accept the role before funding")
    compliance.check_checkout_client(client)
    compliance.check_limits(db, deal)
    if deal.rail == "crypto" and compliance.kyc_required(deal) and not deal.kyc_cleared:
        raise Conflict("this amount needs an identity check by a partner first; crypto deals above the threshold "
                       "are not available yet")
    if deal.buyer_group_id:
        return _fund_from_group(db, deal, user_id, vote_id, key)
    if deal.rail == "card":
        try:
            hold = get_card_provider().create_hold(deal.id, deal.total_minor, deal.currency, key,
                                                   seller_account=deal.seller_account)
        except ValueError as exc:  # e.g. the seller has not onboarded with the payment partner yet
            raise Conflict(str(exc)) from exc
        deal.provider, deal.hold_ref = getattr(get_card_provider(), "name", "card"), hold["ref"]
        record(db, deal, user_id, "funding_started", None, idem_key=key, provider=deal.provider)
        out = funding_status(deal)
        out.update(checkout_url=hold.get("checkout_url"), client_secret=hold.get("client_secret"))
        return out
    if not deal.address:
        raise Conflict("all three public keys (buyer, seller and the accepted arbiter) must be registered first")
    record(db, deal, user_id, "funding_started", None, idem_key=key)
    return funding_status(deal)


def _fund_from_group(db: Session, deal: EscrowDeal, user_id: str, vote_id: str | None, key: str) -> dict:
    if not _group_vote_passed(db, deal, vote_id):
        raise Forbidden("spending from the group wallet needs a passed governance vote")
    try:
        from agora.modules.payments import api as payments
    except ImportError as exc:
        raise Conflict("group wallets are not available yet") from exc
    getter = getattr(payments, "get_or_create_wallet", None)
    wallet_id = (getter(db, "group", deal.buyer_group_id, deal.currency)["wallet_id"] if getter
                 else f"group:{deal.buyer_group_id}")
    ok = payments.charge_wallet(db, wallet_id, deal.total_minor, f"escrow {deal.id}: {deal.title}", key)
    if not ok:
        raise Conflict("group wallet charge failed")
    deal.group_vote_id, deal.provider = vote_id, "group_wallet"
    record(db, deal, user_id, "funded", "funded", idem_key=key, source="group_wallet", vote_id=vote_id)
    return funding_status(deal)


def _group_vote_passed(db: Session, deal: EscrowDeal, vote_id: str | None) -> bool:
    if not vote_id:
        return False
    try:
        from agora.modules.governance import api as governance
    except ImportError:
        return False  # fail closed: no governance module, no group spending
    try:
        res = governance.vote_result(db, vote_id)
    except Exception:  # noqa: BLE001 - unknown vote: fail closed
        return False
    return bool(res.get("passed")) and res.get("group_id") == deal.buyer_group_id


def mark_funded(db: Session, deal: EscrowDeal, source: str, amount_minor: int | None = None) -> EscrowDeal:
    if deal.state in ("funded", "in_progress", "disputed", "released", "closed"):
        return deal
    _expect(deal, "accepted")
    if amount_minor is not None and amount_minor < deal.total_minor:
        raise Conflict("funding is below the deal total")
    record(db, deal, None, "funded", "funded", source=source)
    _notify(db, deal.seller_id, "escrow_funded", "Escrow funded: you can start", deal)
    return deal


def card_webhook(db: Session, body: bytes, signature: str) -> dict:
    evt = get_card_provider().parse_webhook(body, signature)
    if evt.get("type") == "account_ready" and evt.get("account"):  # partner finished the seller's KYC
        deals = db.execute(select(EscrowDeal).where(EscrowDeal.seller_account == evt["account"])).scalars().all()
        for d in deals:
            d.kyc_cleared = True
        return {"account": evt["account"], "deals": len(deals)}
    deal = db.execute(select(EscrowDeal).where(EscrowDeal.hold_ref == evt.get("hold_ref"))).scalar_one_or_none()
    if deal is None:
        raise NotFound("unknown hold")
    if evt["type"] == "funded":
        mark_funded(db, deal, "card")
    elif evt["type"] == "kyc_cleared":
        deal.kyc_cleared = True
    return {"deal_id": deal.id, "state": deal.state}


def check_chain_funding(db: Session, deal_id: str, user_id: str) -> EscrowDeal:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    if deal.rail != "crypto" or not deal.address:
        raise BadRequest("no escrow address for this deal")
    if deal.state == "accepted":
        seen = get_chain_watcher().funded_amount(deal.address)
        if seen >= deal.total_minor:
            mark_funded(db, deal, "chain", seen)
    return deal


def funding_status(deal: EscrowDeal) -> dict:
    return {"deal_id": deal.id, "state": deal.state, "rail": deal.rail, "amount_minor": deal.total_minor,
            "currency": deal.currency, "address": deal.address, "kyc_required": compliance.kyc_required(deal),
            "web_only_checkout": compliance.get_config().web_only_checkout,
            "notice": "Agora never holds funds. Cards: payment on acceptance (the processor holds the money in the "
                      "seller's own account; not escrow). Crypto: a 2-of-3 wallet Agora cannot spend."}


# --- work ------------------------------------------------------------------------------------------
def start(db: Session, deal_id: str, user_id: str) -> EscrowDeal:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "seller")
    if deal.state == "in_progress":
        return deal
    _expect(deal, "funded")
    record(db, deal, user_id, "started", "in_progress")
    return deal


def deliver(db: Session, deal_id: str, milestone_id: str, user_id: str, file_hashes: list[str] | None = None,
            seal_id: str | None = None, note: str = "") -> EscrowMilestone:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "seller")
    ms = get_milestone(db, deal, milestone_id)
    if ms.state == "delivered":
        return ms
    _expect(deal, "funded", "in_progress")
    if ms.state != "pending":
        raise Conflict(f"milestone is {ms.state}")
    hashes = [h.lower() for h in (file_hashes or [])]
    if any(not HEX64.match(h) for h in hashes):
        raise BadRequest("file hashes must be SHA-256 hex digests")
    if ms.condition == "deadline" and ms.deadline and utcnow() > _aware(ms.deadline):
        raise Conflict("the milestone deadline has passed")
    if deal.state == "funded":
        record(db, deal, user_id, "started", "in_progress")
    ms.evidence = {"sha256": hashes, "seal_id": seal_id, "note": note[:2000], "delivered_at": utcnow().isoformat(),
                   "seller_signoff": True}
    ms.state = "delivered"
    record(db, deal, user_id, "delivered", None, milestone_id=ms.id)
    _notify(db, deal.buyer_id, "escrow_delivered", "A milestone was delivered", deal)
    return ms


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _notify(db: Session, user_id: str | None, kind: str, title: str, deal: EscrowDeal) -> None:
    if not user_id:
        return
    try:
        from agora.core.notify import notify

        notify(db, user_id, kind, title, deal.title, {"deal_id": deal.id})
    except Exception:
        log.exception("escrow notify failed")
