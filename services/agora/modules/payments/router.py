"""Payments routes. Anything that pays uses require_adult_human (18+, the founder 2026-12-06); every route checks membership/ownership."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_adult_human
from agora.core.db import get_db
from agora.core.errors import BadRequest, Forbidden

from . import checkout as co
from . import inbox, ledger, splits
from .ledger import POOL_OWNER_ID
from .models import Wallet
from .providers import WebhookError

router = APIRouter(prefix="/payments", tags=["payments"])
NOT_CUSTODY = ("Funds are held by the licensed payment partner (Stripe) or by the group's own BTCPay store, "
               "not by Agora. Top-ups happen on the web.")


class CheckoutIn(BaseModel):
    amount_minor: int = Field(gt=0, strict=True)
    method: Literal["card", "crypto"] = "card"


class ContributionCheckoutIn(BaseModel):
    method: Literal["card", "crypto"] = "card"


class PlanIn(BaseModel):
    mode: Literal["single", "equal", "custom"]
    monthly_amount_minor: int = Field(gt=0, strict=True)
    payer_user_id: str | None = None
    shares_bps: dict[str, int] | None = None
    name: str = "Monthly contribution"
    currency: str = "USD"


class PlanPatch(BaseModel):
    mode: Literal["single", "equal", "custom"] | None = None
    monthly_amount_minor: int | None = Field(default=None, gt=0, strict=True)
    payer_user_id: str | None = None
    shares_bps: dict[str, int] | None = None
    name: str | None = None
    active: bool | None = None


def _can_view(db: Session, w: Wallet, p: Principal) -> bool:
    if w.owner_kind == "group":
        return groups.is_member(db, w.owner_id, p.user_id)
    if w.owner_kind == "user":
        return w.owner_id == p.user_id
    return p.is_admin


def _view(db: Session, w: Wallet) -> dict:
    return {**ledger.wallet_dict(db, w), "notice": NOT_CUSTODY}


@router.get("/groups/{group_id}/wallet")
def group_wallet(group_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)) -> dict:
    groups.require_member(db, group_id, p.user_id)
    return _view(db, ledger.get_or_create(db, "group", group_id))


@router.get("/me/wallet")
def my_wallet(db: Session = Depends(get_db), p: Principal = Depends(get_principal)) -> dict:
    return _view(db, ledger.get_or_create(db, "user", p.user_id))


@router.get("/pool")
def pool(db: Session = Depends(get_db), p: Principal = Depends(get_principal)) -> dict:
    w = ledger.get_or_create(db, "pool", POOL_OWNER_ID)
    return {"wallet_id": w.id, "balance_minor": ledger.balance(db, w.id), "currency": w.currency, "notice": NOT_CUSTODY}


@router.get("/wallets/{wallet_id}/ledger")
def wallet_ledger(wallet_id: str, limit: int = 100, db: Session = Depends(get_db),
                  p: Principal = Depends(get_principal)) -> dict:
    w = db.get(Wallet, wallet_id)
    if w is None or not _can_view(db, w, p):
        raise Forbidden("no access to this wallet")
    return {"wallet": _view(db, w), "entries": ledger.history(db, w.id, limit)}


@router.post("/wallets/{wallet_id}/checkout")
def wallet_checkout(wallet_id: str, body: CheckoutIn, db: Session = Depends(get_db),
                    p: Principal = Depends(require_adult_human)) -> dict:
    w = db.get(Wallet, wallet_id)
    # card top-ups go to the user's own/group wallets or the pay-it-forward pool only: never into a deal's escrow
    # wallet or the escrow fee pool (money there must come from a ledger transfer)
    if w is None or (w.owner_kind == "pool" and w.owner_id != POOL_OWNER_ID) or \
            (w.owner_kind != "pool" and not _can_view(db, w, p)):
        raise Forbidden("no access to this wallet")
    return {**co.create_checkout(db, w.id, p.user_id, body.amount_minor, body.method), "notice": NOT_CUSTODY}


def charter_requires_vote(db: Session, group_id: str) -> bool:
    """True when the group's charter money rule asks for a vote/agreement (governance module, lazily)."""
    try:
        from agora.modules.governance import api as gov
        rule = str(gov.charter_rules(db, group_id).get("money", "")).lower()
    except (ImportError, AttributeError):
        return False
    return any(w in rule for w in ("vote", "agree", "consent"))


def _governed(db: Session, group_id: str, p: Principal, action: str, payload: dict) -> JSONResponse | None:
    """If the group's charter puts money rules to a vote, open a proposal instead of applying the change."""
    if not charter_requires_vote(db, group_id):
        return None
    from agora.modules.governance import api as gov

    from .handlers import GOV_ACTION

    proposal = gov.propose(db, group_id, p.user_id, GOV_ACTION, {"action": action, **payload},
                           title=f"Change the group's payment split ({action})")
    pid = proposal.get("id") or proposal.get("proposal_id")
    return JSONResponse(status_code=202, content={"status": "proposed", "proposal_id": pid})


@router.get("/groups/{group_id}/plans")
def list_plans(group_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)) -> list[dict]:
    from sqlalchemy import select

    from .models import SplitPlan

    groups.require_member(db, group_id, p.user_id)
    rows = db.execute(select(SplitPlan).where(SplitPlan.group_id == group_id)).scalars().all()
    return [splits.plan_dict(db, r) for r in rows]


@router.post("/groups/{group_id}/plans", status_code=201)
def create_plan(group_id: str, body: PlanIn, db: Session = Depends(get_db), p: Principal = Depends(require_adult_human)):
    groups.require_group_admin(db, group_id, p.user_id)
    data = body.model_dump()
    splits.validate_plan(body.mode, body.monthly_amount_minor, body.payer_user_id, body.shares_bps,
                         groups.member_ids(db, group_id, humans_only=True))
    gov = _governed(db, group_id, p, "create", {"group_id": group_id, "plan": data})
    if gov is not None:
        return gov
    return splits.plan_dict(db, splits.create_plan(db, group_id, p.user_id, **data))


@router.patch("/plans/{plan_id}")
def patch_plan(plan_id: str, body: PlanPatch, db: Session = Depends(get_db), p: Principal = Depends(require_adult_human)):
    plan = splits.get_plan(db, plan_id)
    groups.require_group_admin(db, plan.group_id, p.user_id)
    changes = body.model_dump(exclude_unset=True)
    gov = _governed(db, plan.group_id, p, "update", {"plan_id": plan_id, "changes": changes})
    if gov is not None:
        return gov
    return splits.plan_dict(db, splits.update_plan(db, plan, changes))


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_adult_human)):
    plan = splits.get_plan(db, plan_id)
    groups.require_group_admin(db, plan.group_id, p.user_id)
    gov = _governed(db, plan.group_id, p, "update", {"plan_id": plan_id, "changes": {"active": False}})
    if gov is not None:
        return gov
    splits.update_plan(db, plan, {"active": False})
    return {"status": "deactivated"}


@router.get("/groups/{group_id}/contributions")
def list_contributions(group_id: str, period: str | None = None, db: Session = Depends(get_db),
                       p: Principal = Depends(get_principal)) -> list[dict]:
    groups.require_member(db, group_id, p.user_id)
    return [splits.contribution_dict(r) for r in splits.contributions(db, group_id, period)]


@router.post("/groups/{group_id}/contributions/open")
def open_contributions(group_id: str, period: str | None = None, db: Session = Depends(get_db),
                       p: Principal = Depends(require_adult_human)) -> dict:
    from sqlalchemy import select

    from agora.core.ids import utcnow

    from .models import SplitPlan

    groups.require_group_admin(db, group_id, p.user_id)
    period = period or utcnow().strftime("%Y-%m")
    if len(period) != 7 or period[4] != "-" or not (period[:4] + period[5:]).isdigit():
        raise BadRequest("period must be YYYY-MM")
    plans = db.execute(select(SplitPlan).where(SplitPlan.group_id == group_id, SplitPlan.active.is_(True))).scalars().all()
    return {"opened": sum(splits.open_period(db, pl, period) for pl in plans), "period": period}


@router.post("/contributions/{contribution_id}/checkout")
def contribution_checkout(contribution_id: str, body: ContributionCheckoutIn, db: Session = Depends(get_db),
                          p: Principal = Depends(require_adult_human)) -> dict:
    r = splits.get_contribution(db, contribution_id)
    # The member themselves, or any member of the group as a sponsor ("anyone may pay someone else's share").
    groups.require_member(db, r.group_id, p.user_id)
    if r.status != "open":
        raise BadRequest("contribution is already settled")
    out = co.create_checkout(db, r.wallet_id, p.user_id, r.amount_minor, body.method, contribution_id=r.id)
    return {**out, "notice": NOT_CUSTODY}


@router.post("/contributions/{contribution_id}/cover-from-pool")
def cover_from_pool(contribution_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_adult_human)) -> dict:
    r = splits.get_contribution(db, contribution_id)
    groups.require_group_admin(db, r.group_id, p.user_id)
    pool_w = ledger.get_or_create(db, "pool", POOL_OWNER_ID, ledger.get_wallet(db, r.wallet_id).currency)
    if not splits.cover_from_pool(db, r.id, pool_w.id):
        raise BadRequest("the pay-it-forward pool cannot cover this share right now")
    return splits.contribution_dict(r)


@router.post("/webhooks/{provider}")
async def webhook(provider: Literal["fake", "stripe", "btcpay"], request: Request, db: Session = Depends(get_db)):
    from agora.core.config import get_settings

    if provider == "fake" and get_settings().env not in ("dev", "test"):
        return JSONResponse(status_code=404, content={"detail": "not found"})  # SEC-001: fake provider is dev/test only
    body = await request.body()
    try:
        row = inbox.store(db, provider, body, dict(request.headers))
    except WebhookError as exc:
        return JSONResponse(status_code=400, content={"detail": f"webhook rejected: {exc}"})
    db.commit()  # audit C5: the verified event is durable before anything else happens (and before any 2xx)
    row = inbox.process(db, row.id)
    db.commit()  # commit the outcome before answering, so a 2xx is never sent for an unsaved result
    code, content = inbox.response(row)
    return JSONResponse(status_code=code, content=content)


@router.get("/admin/webhooks")
def list_webhooks(status: Literal["pending", "processed", "ignored", "held", "dead"] = "dead", limit: int = 100,
                  db: Session = Depends(get_db), p: Principal = Depends(require_admin)) -> list[dict]:
    """Staff: the webhook inbox, dead letters by default (unknown checkouts, amount mismatches, failures)."""
    from sqlalchemy import select

    from .models import WebhookInbox

    rows = db.execute(select(WebhookInbox).where(WebhookInbox.status == status)
                      .order_by(WebhookInbox.received_at.desc()).limit(min(max(limit, 1), 500))).scalars().all()
    return [inbox.inbox_dict(r) for r in rows]


@router.post("/admin/webhooks/{row_id}/retry")
def retry_webhook(row_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_admin)) -> dict:
    """Staff: retry a dead-lettered or held webhook after fixing its cause."""
    return inbox.inbox_dict(inbox.retry_dead(db, row_id))
