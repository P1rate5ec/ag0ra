"""HTTP routes for the escrow flow. Money-affecting and signing steps require a human (no AI agents)."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_moderator
from agora.core.db import get_db
from agora.core.errors import BadRequest, NotFound
from agora.modules.account.api import Adult, AdultHuman
from agora.modules.staffaudit import api as staffaudit

from . import api, arbiterdraw, dealcard, rules, service, settlement

router = APIRouter(prefix="/escrow", tags=["escrow"])
Human = Annotated[Principal, Depends(require_human)]
Anyone = Annotated[Principal, Depends(get_principal)]
Moderator = Annotated[Principal, Depends(require_moderator)]
DB = Annotated[Session, Depends(get_db)]

DISCLAIMER = ("Agora never holds or moves funds. Cards: payment on acceptance (the processor holds the money in the "
              "seller's own account; this is not escrow). Crypto: buyer, seller and the named arbiter hold the keys; "
              "Agora holds none. This is not legal, tax or financial advice.")


class MilestoneIn(BaseModel):
    amount_minor: int = Field(gt=0)
    description: str = ""
    condition: str = "both_sign_off"
    params: dict = Field(default_factory=dict)
    deadline: datetime | None = None


class DealIn(BaseModel):
    seller_id: str
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    purpose: str = "other"
    currency: str = "USD"
    rail: str = "card"
    buyer_id: str | None = None
    buyer_group_id: str | None = None
    fee_bps: int | None = None
    network: str | None = None
    milestones: list[MilestoneIn] = Field(min_length=1)
    card: dict | None = None
    arbiter_id: str | None = None


class CardIn(BaseModel):
    deliverable: str | None = None
    check: dict | None = None
    licence: dict | None = None
    review_window_hours: int | None = None
    delivery_deadline: datetime | None = None
    grace_hours: int | None = None
    expertise: list[str] | None = None


class ArbiterIn(BaseModel):
    arbiter_id: str


class ArbiterRespondIn(BaseModel):
    accept: bool
    pubkey: str | None = None


class ArbiterDecisionIn(BaseModel):
    """Exactly three possible outcomes; any other field (a destination, an address) is rejected."""

    model_config = ConfigDict(extra="forbid")
    outcome: Literal["pay_seller", "refund_buyer", "split"]
    buyer_bps: int | None = Field(default=None, ge=0, le=10_000)


class PubkeyIn(BaseModel):
    pubkey: str
    payout_address: str | None = Field(default=None, max_length=100)


class SellerAccountIn(BaseModel):
    country: str = Field(default="CA", min_length=2, max_length=2)
    return_url: str = Field(max_length=500)
    refresh_url: str = Field(max_length=500)


class CosignIn(BaseModel):
    psbt: str | None = Field(default=None, max_length=200_000)  # base64 PSBT signed by the caller's own wallet


class FundIn(BaseModel):
    vote_id: str | None = None
    client: str | None = None


class DeliverIn(BaseModel):
    file_hashes: list[str] = Field(default_factory=list)
    seal_id: str | None = None
    note: str = ""


class DisputeIn(BaseModel):
    statement: str = Field(min_length=1, max_length=5000)


class MediatorIn(BaseModel):
    mediator_id: str


class ResolutionIn(BaseModel):
    buyer_bps: int = Field(ge=0, le=10_000)
    seller_bps: int = Field(ge=0, le=10_000)


def _commit_payouts(db: Session) -> None:
    """Commit the claimed payouts now so the provider calls (outbox, after commit) run before the response is
    built; the reply then shows 'released' when the partner answered, or 'releasing' while it retries (audit C2)."""
    db.commit()


def _settled(db: Session, out: dict) -> dict:
    """A resolution result re-read after the payouts ran (state/outcome may have moved to closed)."""
    if isinstance(out, dict) and out.get("deal_id"):
        deal = service.get_deal(db, out["deal_id"])
        out = {**out, "state": deal.state, "outcome": deal.outcome}
    return out


def _view(db: Session, deal_id: str, user_id: str) -> dict:
    deal = service.get_deal(db, deal_id)
    role = dealcard.viewer_role(db, deal, user_id)  # buyer, seller or the named arbiter; 404 for anyone else
    out = api.deal_status(db, deal_id)
    out["your_role"] = role
    out["notice"] = DISCLAIMER
    return out


@router.post("/deals", response_model=None)
def create(body: DealIn, p: Adult, db: DB) -> dict | JSONResponse:
    """Humans create deals; an AI agent may only when passport.api.authorize_spend allows it."""
    fee = body.fee_bps if p.is_moderator else None  # only staff may override the configured fee
    ms = [m.model_dump() for m in body.milestones]
    try:
        out = api.create_deal(db, p.user_id, body.seller_id, body.title, ms, buyer_id=body.buyer_id,
                              buyer_group_id=body.buyer_group_id, description=body.description, purpose=body.purpose,
                              currency=body.currency, rail=body.rail, fee_bps=fee, network=body.network,
                              card=body.card, arbiter_id=body.arbiter_id, agent_id=p.user_id if p.is_agent else None)
    except dealcard.AgentNeedsHuman as exc:
        # still refused; returning (not raising) keeps the owner's pending approval and notification
        return JSONResponse(status_code=403, content={"detail": exc.detail, "needs_human": True,
                                                      "approval_id": exc.approval_id})
    return _view(db, out["id"], p.user_id)


@router.get("/deals")
def my_deals(p: Anyone, db: DB) -> list[dict]:
    """Deals where you are the buyer, the seller or the named arbiter (nominated or accepted)."""
    keys = ("id", "title", "state", "total_minor", "currency", "rail", "buyer_id", "seller_id")
    out = [{k: d[k] for k in keys} | {"your_role": "seller" if d["seller_id"] == p.user_id else "buyer"}
           for d in api.export_user_data(db, p.user_id)["escrow_deals"]]
    seen = {d["id"] for d in out}
    for deal_id in service.arbiter_deal_ids(db, p.user_id):
        if deal_id not in seen:
            out.append({k: v for k, v in api.deal_status(db, deal_id).items() if k in keys} | {"your_role": "arbiter"})
    return out


@router.get("/deals/{deal_id}")
def get_deal(deal_id: str, p: Anyone, db: DB) -> dict:
    return _view(db, deal_id, p.user_id)


@router.get("/deals/{deal_id}/audit")
def audit(deal_id: str, p: Anyone, db: DB) -> list[dict]:
    from sqlalchemy import select

    from .models import EscrowEvent

    dealcard.viewer_role(db, service.get_deal(db, deal_id), p.user_id)
    rows = db.execute(select(EscrowEvent).where(EscrowEvent.deal_id == deal_id).order_by(EscrowEvent.created_at))
    return [{"action": e.action, "from": e.from_state, "to": e.to_state, "actor_id": e.actor_id, "data": e.data,
             "at": e.created_at.isoformat()} for e in rows.scalars()]


@router.post("/deals/{deal_id}/propose")
def propose(deal_id: str, p: AdultHuman, db: DB) -> dict:
    service.propose(db, deal_id, p.user_id)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/sign")
def sign(deal_id: str, p: AdultHuman, db: DB) -> dict:
    service.sign(db, deal_id, p.user_id)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/pubkey")
def pubkey(deal_id: str, body: PubkeyIn, p: AdultHuman, db: DB) -> dict:
    service.set_pubkey(db, deal_id, p.user_id, body.pubkey, body.payout_address)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/seller-account")
def seller_account(deal_id: str, body: SellerAccountIn, p: AdultHuman, db: DB) -> dict:
    return service.onboard_seller(db, deal_id, p.user_id, body.country, body.return_url, body.refresh_url)


@router.post("/deals/{deal_id}/cancel")
def cancel(deal_id: str, p: AdultHuman, db: DB) -> dict:
    service.cancel(db, deal_id, p.user_id)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/fund")
def fund(deal_id: str, body: FundIn, p: AdultHuman, db: DB,
         idempotency_key: Annotated[str | None, Header()] = None, x_agora_client: Annotated[str | None, Header()] = None) -> dict:
    return service.fund(db, deal_id, p.user_id, client=body.client or x_agora_client, idem_key=idempotency_key,
                        vote_id=body.vote_id)


@router.post("/deals/{deal_id}/check-funding")
def check_funding(deal_id: str, p: Anyone, db: DB) -> dict:
    service.check_chain_funding(db, deal_id, p.user_id)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/start")
def start(deal_id: str, p: AdultHuman, db: DB) -> dict:
    service.start(db, deal_id, p.user_id)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/milestones/{milestone_id}/deliver")
def deliver(deal_id: str, milestone_id: str, body: DeliverIn, p: AdultHuman,
            db: DB) -> dict:
    service.deliver(db, deal_id, milestone_id, p.user_id, body.file_hashes, body.seal_id, body.note)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/milestones/{milestone_id}/approve")
def approve(deal_id: str, milestone_id: str, p: AdultHuman, db: DB,
            idempotency_key: Annotated[str | None, Header()] = None) -> dict:
    settlement.approve_release(db, deal_id, milestone_id, p.user_id, idempotency_key)
    _commit_payouts(db)
    return _view(db, deal_id, p.user_id)


@router.get("/deals/{deal_id}/milestones/{milestone_id}/psbt")
def psbt(deal_id: str, milestone_id: str, p: Human, db: DB) -> dict:
    return settlement.spend_for_signing(db, deal_id, milestone_id, p.user_id)


@router.post("/deals/{deal_id}/milestones/{milestone_id}/cosign")
def cosign(deal_id: str, milestone_id: str, p: AdultHuman, db: DB, body: CosignIn | None = None) -> dict:
    settlement.cosign(db, deal_id, milestone_id, p.user_id, body.psbt if body else None)
    return _view(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/dispute")
def dispute(deal_id: str, body: DisputeIn, p: AdultHuman, db: DB) -> dict:
    return settlement.open_dispute(db, deal_id, p.user_id, body.statement)


@router.post("/disputes/{dispute_id}/mediator")
def mediator(dispute_id: str, body: MediatorIn, p: Moderator,
             db: DB) -> dict:
    d = settlement.assign_mediator(db, dispute_id, body.mediator_id, p.user_id)
    staffaudit.record(db, p, "escrow.assign_mediator", [body.mediator_id], ("escrow_dispute", dispute_id))
    return {"dispute_id": d.id, "mediator_id": d.mediator_id}


@router.post("/disputes/{dispute_id}/resolve")
def resolve(dispute_id: str, body: ResolutionIn, p: AdultHuman,
            db: DB) -> dict:
    out = settlement.resolve_local(db, dispute_id, p.user_id, p.is_moderator, body.buyer_bps, body.seller_bps)
    if p.is_moderator:
        staffaudit.audited(db, p, "escrow.resolve", out, ("escrow_dispute", dispute_id))
    _commit_payouts(db)
    return _settled(db, out)


@router.post("/disputes/{dispute_id}/apply-split")
def apply_split(dispute_id: str, body: ResolutionIn, p: Moderator,
                db: DB) -> dict:
    """Staff apply the money split decided through the governance ladder (mediation/arbitration outcome)."""
    if p.is_agent:
        raise BadRequest("a human must apply a resolution")
    out = staffaudit.audited(db, p, "escrow.apply_split", settlement.apply_resolution(db, dispute_id, body.model_dump(),
                             actor=p.user_id), ("escrow_dispute", dispute_id))
    _commit_payouts(db)
    return _settled(db, out)


@router.post("/webhooks/card")
async def card_webhook(request: Request, db: DB,
                       x_signature: Annotated[str | None, Header()] = None,
                       stripe_signature: Annotated[str | None, Header()] = None) -> dict:
    from agora.core.config import get_settings

    from .providers import FakeCardEscrow, get_card_provider

    if isinstance(get_card_provider(), FakeCardEscrow) and get_settings().env not in ("dev", "test"):
        raise NotFound("not found")  # SEC-022: the fake card webhook is dev/test only
    body = await request.body()
    try:
        return service.card_webhook(db, body, x_signature or stripe_signature or "")
    except ValueError as exc:
        raise BadRequest("invalid webhook") from exc


# --- Deal Card, named arbiter, release rules -------------------------------------------------------
@router.get("/deals/{deal_id}/card")
def deal_card(deal_id: str, p: Anyone, db: DB) -> dict:
    return dealcard.build_card(db, deal_id, p.user_id)


@router.patch("/deals/{deal_id}/card")
def edit_card(deal_id: str, body: CardIn, p: AdultHuman, db: DB) -> dict:
    dealcard.update_card(db, deal_id, p.user_id, body.model_dump(exclude_none=True))
    return dealcard.build_card(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/arbiter")
def name_arbiter(deal_id: str, body: ArbiterIn, p: AdultHuman, db: DB) -> dict:
    dealcard.nominate_arbiter(db, deal_id, p.user_id, body.arbiter_id)
    return dealcard.build_card(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/arbiter/respond")
def arbiter_respond(deal_id: str, body: ArbiterRespondIn, p: AdultHuman, db: DB) -> dict:
    dealcard.respond_arbiter(db, deal_id, p.user_id, body.accept, body.pubkey)
    if not body.accept:  # a declined arbiter no longer sees the card
        return {"deal_id": deal_id, "your_role": None, "arbiter": {"user_id": p.user_id, "status": "declined"}}
    return dealcard.build_card(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/arbiter/decide")
def arbiter_decide(deal_id: str, body: ArbiterDecisionIn, p: AdultHuman, db: DB) -> dict:
    out = dealcard.decide(db, deal_id, p.user_id, body.outcome, body.buyer_bps)
    _commit_payouts(db)
    return _settled(db, out)


@router.post("/deals/{deal_id}/milestones/{milestone_id}/release-on-check")
def release_on_check(deal_id: str, milestone_id: str, p: AdultHuman, db: DB) -> dict:
    """Moves money (a passed check pays the seller): a human only, never an AI agent (review round 2, finding 6)."""
    rules.release_on_check(db, deal_id, milestone_id, p.user_id)
    _commit_payouts(db)
    return _view(db, deal_id, p.user_id)


class StrikeIn(BaseModel):
    candidate_id: str


@router.post("/deals/{deal_id}/arbiter/draw")
def arbiter_draw(deal_id: str, p: AdultHuman, db: DB) -> dict:
    return {"candidates": arbiterdraw.propose_candidates(db, deal_id, p.user_id)}


@router.post("/deals/{deal_id}/arbiter/strike")
def arbiter_strike(deal_id: str, body: StrikeIn, p: AdultHuman, db: DB) -> dict:
    return arbiterdraw.strike(db, deal_id, p.user_id, body.candidate_id)


@router.get("/deals/{deal_id}/evidence-pack")
def evidence_pack(deal_id: str, p: Anyone, db: DB) -> dict:
    return arbiterdraw.evidence_pack(db, deal_id, p.user_id)


# --- group funding vote, payout retries, held funding (Kimi audit C2/C4/H11) ----------------------------------
@router.post("/deals/{deal_id}/funding-vote", status_code=201)
def funding_vote(deal_id: str, p: AdultHuman, db: DB) -> dict:
    """A buyer-group admin opens the group's `escrow_fund` vote on this deal's exact terms; fund with its id."""
    from . import fundingvote

    return fundingvote.propose_vote(db, deal_id, p.user_id)


@router.post("/deals/{deal_id}/milestones/{milestone_id}/retry-payout")
def retry_payout(deal_id: str, milestone_id: str, p: AdultHuman, db: DB) -> dict:
    """A payout/refund the partner failed or the bank returned is sent again (same destination, new key)."""
    from . import payout

    staff = p.is_moderator and dealcard_role(db, deal_id, p.user_id) is None
    payout.retry(db, deal_id, milestone_id, p.user_id, is_moderator=p.is_moderator)
    if staff:
        staffaudit.record(db, p, "escrow.retry_payout", [], ("escrow_deal", deal_id))
    _commit_payouts(db)
    return api.deal_status(db, deal_id) if staff else _view(db, deal_id, p.user_id)


class FundingReviewIn(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=500)


@router.post("/deals/{deal_id}/funding-review")
def funding_review(deal_id: str, body: FundingReviewIn, p: Moderator, db: DB) -> dict:
    """Staff decide a funding the partner reported with a different amount/currency/account (held, not funded)."""
    from . import webhooks

    if p.is_agent:
        raise BadRequest("a human must review funding")
    out = staffaudit.audited(db, p, "escrow.funding_review",
                             webhooks.review_funding(db, deal_id, p.user_id, body.accept, body.note),
                             ("escrow_deal", deal_id))
    _commit_payouts(db)
    return out


def dealcard_role(db: Session, deal_id: str, user_id: str) -> str | None:
    try:
        return dealcard.viewer_role(db, service.get_deal(db, deal_id), user_id)
    except NotFound:
        return None
