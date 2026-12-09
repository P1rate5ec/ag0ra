"""Split plans and monthly contribution requests.

Modes: single (one person pays), equal (every human member), custom (basis points summing to 10000).
Rounding: largest-remainder method, so the shares always add up to the exact total; ties go to the
earlier user in a stable (sorted user id) order.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import ledger
from .models import ContributionRequest, SplitPlan

MODES = {"single", "equal", "custom"}
TOTAL_BPS = 10_000
MAX_REMINDERS = 3


def allocate(total_minor: int, weights: list[int]) -> list[int]:
    """Split `total_minor` by integer weights; result sums exactly to the total (largest remainder)."""
    if isinstance(total_minor, bool) or not isinstance(total_minor, int) or total_minor < 0:
        raise BadRequest("total must be a non-negative integer")
    if not weights or any((not isinstance(w, int)) or isinstance(w, bool) or w < 0 for w in weights):
        raise BadRequest("weights must be non-negative integers")
    wsum = sum(weights)
    if wsum <= 0:
        raise BadRequest("weights must not all be zero")
    base = [total_minor * w // wsum for w in weights]
    rems = [total_minor * w % wsum for w in weights]
    left = total_minor - sum(base)
    order = sorted(range(len(weights)), key=lambda i: (-rems[i], i))
    for i in order[:left]:
        base[i] += 1
    assert sum(base) == total_minor
    return base


def validate_plan(mode: str, monthly_amount_minor: int, payer_user_id: str | None, shares_bps: dict[str, int] | None,
                  member_ids: list[str]) -> None:
    if mode not in MODES:
        raise BadRequest("mode must be single, equal or custom")
    ledger._check_amount(monthly_amount_minor)
    members = set(member_ids)
    if mode == "single" and (not payer_user_id or payer_user_id not in members):
        raise BadRequest("single mode needs a payer who is a group member")
    if mode == "custom":
        shares = shares_bps or {}
        if not shares:
            raise BadRequest("custom mode needs shares_bps")
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in shares.values()):
            raise BadRequest("each share must be a positive integer number of basis points")
        if sum(shares.values()) != TOTAL_BPS:
            raise BadRequest("shares_bps must sum to 10000")
        if not set(shares) <= members:
            raise BadRequest("every share holder must be a group member")


def plan_amounts(db: Session, plan: SplitPlan) -> dict[str, int]:
    """Who owes what for one period of this plan."""
    if plan.mode == "single":
        return {plan.payer_user_id: plan.monthly_amount_minor} if plan.payer_user_id else {}
    if plan.mode == "equal":
        ids = sorted(groups.member_ids(db, plan.group_id, humans_only=True))
        if not ids:
            return {}
        return dict(zip(ids, allocate(plan.monthly_amount_minor, [1] * len(ids)), strict=True))
    ids = sorted(plan.shares_bps)
    return dict(zip(ids, allocate(plan.monthly_amount_minor, [int(plan.shares_bps[i]) for i in ids]), strict=True))


def plan_dict(db: Session, p: SplitPlan) -> dict:
    return {"plan_id": p.id, "group_id": p.group_id, "wallet_id": p.wallet_id, "name": p.name, "mode": p.mode,
            "monthly_amount_minor": p.monthly_amount_minor, "payer_user_id": p.payer_user_id,
            "shares_bps": dict(p.shares_bps or {}), "active": p.active, "amounts": plan_amounts(db, p) if p.active else {}}


def create_plan(db: Session, group_id: str, created_by: str, mode: str, monthly_amount_minor: int,
                payer_user_id: str | None = None, shares_bps: dict[str, int] | None = None,
                name: str = "Monthly contribution", currency: str = "USD") -> SplitPlan:
    validate_plan(mode, monthly_amount_minor, payer_user_id, shares_bps, groups.member_ids(db, group_id, humans_only=True))
    w = ledger.get_or_create(db, "group", group_id, currency)
    p = SplitPlan(group_id=group_id, wallet_id=w.id, name=name[:200], mode=mode, monthly_amount_minor=monthly_amount_minor,
                  payer_user_id=payer_user_id if mode == "single" else None,
                  shares_bps=dict(shares_bps or {}) if mode == "custom" else {}, created_by=created_by)
    db.add(p)
    db.flush()
    return p


def get_plan(db: Session, plan_id: str) -> SplitPlan:
    p = db.get(SplitPlan, plan_id)
    if p is None:
        raise NotFound("plan not found")
    return p


def update_plan(db: Session, plan: SplitPlan, changes: dict) -> SplitPlan:
    mode = changes.get("mode", plan.mode)
    amount = changes.get("monthly_amount_minor", plan.monthly_amount_minor)
    payer = changes.get("payer_user_id", plan.payer_user_id)
    shares = changes.get("shares_bps", plan.shares_bps)
    validate_plan(mode, amount, payer, shares, groups.member_ids(db, plan.group_id, humans_only=True))
    plan.mode, plan.monthly_amount_minor = mode, amount
    plan.payer_user_id = payer if mode == "single" else None
    plan.shares_bps = dict(shares or {}) if mode == "custom" else {}
    if changes.get("name"):
        plan.name = str(changes["name"])[:200]
    if "active" in changes and changes["active"] is not None:
        plan.active = bool(changes["active"])
    db.flush()
    return plan


def open_period(db: Session, plan: SplitPlan, period: str) -> int:
    """Create this period's contribution requests (idempotent). Returns how many were created."""
    if not plan.active:
        return 0
    created = 0
    for uid, amt in plan_amounts(db, plan).items():
        exists = db.execute(select(ContributionRequest.id).where(
            ContributionRequest.plan_id == plan.id, ContributionRequest.period == period,
            ContributionRequest.user_id == uid)).first()
        if exists or amt <= 0:
            continue
        try:
            with db.begin_nested():
                db.add(ContributionRequest(plan_id=plan.id, group_id=plan.group_id, wallet_id=plan.wallet_id,
                                           period=period, user_id=uid, amount_minor=amt))
                db.flush()
            created += 1
        except IntegrityError:
            continue
    return created


def open_period_for_all(db: Session, period: str) -> int:
    plans = db.execute(select(SplitPlan).where(SplitPlan.active.is_(True))).scalars().all()
    return sum(open_period(db, p, period) for p in plans)


def contribution_dict(r: ContributionRequest) -> dict:
    return {"contribution_id": r.id, "plan_id": r.plan_id, "group_id": r.group_id, "wallet_id": r.wallet_id,
            "period": r.period, "user_id": r.user_id, "amount_minor": r.amount_minor, "status": r.status,
            "paid_by": r.paid_by, "paid_at": r.paid_at.isoformat() if r.paid_at else None}


def contributions(db: Session, group_id: str, period: str | None = None) -> list[ContributionRequest]:
    stmt = select(ContributionRequest).where(ContributionRequest.group_id == group_id)
    if period:
        stmt = stmt.where(ContributionRequest.period == period)
    return list(db.execute(stmt.order_by(ContributionRequest.period.desc(), ContributionRequest.user_id)).scalars().all())


def get_contribution(db: Session, contribution_id: str) -> ContributionRequest:
    r = db.get(ContributionRequest, contribution_id)
    if r is None:
        raise NotFound("contribution not found")
    return r


def mark_contribution_paid(db: Session, contribution_id: str, paid_by: str) -> None:
    r = db.get(ContributionRequest, contribution_id)
    if r is None or r.status != "open":
        return  # already paid: extra money simply stays in the group wallet
    r.status, r.paid_by, r.paid_at = "paid", paid_by, utcnow()
    db.flush()
    if paid_by not in (r.user_id, "pool"):
        notify(db, r.user_id, "payments.share_sponsored", "Someone paid your share",
               "Your contribution for this month was covered.", {"contribution_id": r.id, "group_id": r.group_id})


def cover_from_pool(db: Session, contribution_id: str, pool_wallet_id: str) -> bool:
    """Pay a share from the pay-it-forward pool. False if the pool cannot cover it."""
    from .killswitch import require_payments_open

    require_payments_open(db)
    r = get_contribution(db, contribution_id)
    if r.status != "open":
        raise Conflict("contribution is not open")
    ok = ledger.transfer(db, pool_wallet_id, r.wallet_id, r.amount_minor, "pay-it-forward pool", f"pool:{r.id}",
                        operation=f"contribution:{r.id}")
    if ok:
        mark_contribution_paid(db, r.id, paid_by="pool")
    return ok


def send_reminders(db: Session, period: str) -> int:
    open_rows = db.execute(select(ContributionRequest).where(
        ContributionRequest.period == period, ContributionRequest.status == "open",
        ContributionRequest.reminders_sent < MAX_REMINDERS)).scalars().all()
    for r in open_rows:
        notify(db, r.user_id, "payments.contribution_due", "Your group contribution is due",
               "Open the group's wallet on the web to pay your share.",
               {"contribution_id": r.id, "group_id": r.group_id, "amount_minor": r.amount_minor, "period": period})
        r.reminders_sent += 1
    db.flush()
    return len(open_rows)
