"""Funding: card hold, crypto deposit, group wallet (vote-bound) and the funded transition. Re-exported by
service.py (callers keep using `service.fund`, `service.mark_funded`, ...)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden

from . import compliance
from .models import EscrowDeal
from .providers import get_card_provider, get_chain_watcher
from .service import _expect, _notify, already_done, get_deal, record, require_role


# --- funding ---------------------------------------------------------------------------------------
def funding_key(deal: EscrowDeal) -> str:
    """Server-only provider key for this deal's current funding attempt (Kimi repro #2: a caller's
    Idempotency-Key is never sent to a provider or the ledger, so reusing one across deals cannot cross them)."""
    n = int((deal.meta or {}).get("fund_attempt", 1))
    return f"fund:{deal.id}" if n == 1 else f"fund:{deal.id}:a{n}"


def fund(db: Session, deal_id: str, user_id: str, client: str | None = None, idem_key: str | None = None,
         vote_id: str | None = None) -> dict:
    """`idem_key` (client Idempotency-Key) is accepted for compatibility; funding is idempotent per deal and
    attempt with the server key `funding_key(deal)`."""
    from .killswitch import require_payments_open
    from .payout import lock_deal

    require_payments_open(db)
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "buyer")
    deal = lock_deal(db, deal.id)  # two concurrent fund calls of one deal serialise
    key = funding_key(deal)
    if deal.state in ("funded", "in_progress", "funding_held") or already_done(db, deal.id, key):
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
    """Kimi C2/C3: the vote must be a passed `escrow_fund` vote of this group on exactly these terms, used once;
    the money moves group wallet -> the deal's own escrow wallet on the internal ledger (never the card partner)."""
    from sqlalchemy.exc import IntegrityError

    from . import fundingvote, walletrail

    fundingvote.check_vote(db, deal, vote_id)
    try:
        with db.begin_nested():  # claim the vote first: the unique index refuses a second deal (race-safe)
            deal.group_vote_id, deal.provider = vote_id, "group_wallet"
            db.flush()
    except IntegrityError as exc:
        raise Forbidden("this vote already funded another deal") from exc
    walletrail.fund(db, deal)
    record(db, deal, user_id, "funded", "funded", idem_key=key, source="group_wallet", vote_id=vote_id)
    _notify(db, deal.seller_id, "escrow_funded", "Escrow funded: you can start", deal)
    return funding_status(deal)


def mark_funded(db: Session, deal: EscrowDeal, source: str, amount_minor: int | None = None,
                reviewed: bool = False) -> EscrowDeal:
    """`reviewed=True`: staff accepted a held funding after checking it with the partner (H11)."""
    if deal.state in ("funded", "in_progress", "disputed", "released", "closed"):
        return deal
    _expect(deal, "accepted", "funding_held") if reviewed else _expect(deal, "accepted")
    if amount_minor is not None and amount_minor < deal.total_minor:
        raise Conflict("funding is below the deal total")
    record(db, deal, None, "funded", "funded", source=source)
    _notify(db, deal.seller_id, "escrow_funded", "Escrow funded: you can start", deal)
    return deal


def card_webhook(db: Session, body: bytes, signature: str) -> dict:
    from .webhooks import card_webhook as handle

    return handle(db, body, signature)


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
