"""Fair-share billing by actual usage, sponsors and the pay-it-forward pool.

All amounts are integers (minor units); shares are computed in basis points (10000 = 100%) with the largest-remainder
method, so they always add up exactly. Agora records and moves ledger entries through `payments.api`; it never holds
funds (processors do) and gives no financial advice. Sponsors and the pool ship behind `AGORA_FLAG_WORKSPACE_SPONSORS`
(OFF: money movement between users needs legal review: FINTRAC/RPAA).
"""
from __future__ import annotations

import logging
import os

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Conflict, NotFound

from .lifecycle import audit
from .models import Sponsorship, UsageReport, Workspace

log = logging.getLogger("agora.workspaces")
BP = 10_000
FLAG = "AGORA_FLAG_WORKSPACE_SPONSORS"


def sponsors_enabled() -> bool:
    return os.environ.get(FLAG, "0") == "1"


def split_exact(total: int, weights: dict[str, int]) -> dict[str, int]:
    """Split `total` by integer weights, summing exactly (largest remainder, ties by id)."""
    w = {k: v for k, v in weights.items() if v > 0}
    wsum = sum(w.values())
    if total < 0 or wsum == 0:
        raise BadRequest("nothing to split")
    base = {k: total * v // wsum for k, v in w.items()}
    rest = total - sum(base.values())
    for k in sorted(w, key=lambda k: (-(total * w[k] % wsum), k))[:rest]:
        base[k] += 1
    return base


def shares_bp(usage: dict[str, int]) -> dict[str, int]:
    """Usage units -> basis points summing to exactly 10000."""
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in usage.values()):
        raise BadRequest("usage units must be non-negative integers")
    return split_exact(BP, usage)


def record_usage(db: Session, ws: Workspace, actor_id: str, usage: dict[str, int], period: int | None = None) -> dict:
    groups.require_group_admin(db, ws.group_id, actor_id)
    members = set(groups.member_ids(db, ws.group_id, humans_only=True))
    if not usage or not set(usage) <= members:
        raise BadRequest("usage may only name current human members")
    shares_bp(usage)  # validates
    period = ws.billing_period if period is None else period
    for uid, units in usage.items():
        row = db.execute(select(UsageReport).where(UsageReport.workspace_id == ws.id, UsageReport.period == period,
                                                   UsageReport.user_id == uid)).scalar_one_or_none()
        if row is None:
            db.add(UsageReport(workspace_id=ws.id, period=period, user_id=uid, units=units))
        else:
            row.units = units
    audit(db, ws, "usage_recorded", actor_id, {"period": period, "members": len(usage)})
    db.flush()
    return {"period": period, "shares_bp": shares_bp(usage)}


def latest_usage(db: Session, ws: Workspace) -> tuple[int | None, dict[str, int]]:
    period = db.execute(select(func.max(UsageReport.period)).where(UsageReport.workspace_id == ws.id)).scalar()
    if period is None:
        return None, {}
    rows = db.execute(select(UsageReport).where(UsageReport.workspace_id == ws.id,
                                                UsageReport.period == period)).scalars().all()
    return period, {r.user_id: r.units for r in rows}


def usage_shares(db: Session, ws: Workspace) -> dict[str, int]:
    """Monthly contribution per member from the latest usage report; equal split when nobody has reported."""
    _, usage = latest_usage(db, ws)
    if not usage or sum(usage.values()) == 0:
        usage = dict.fromkeys(groups.member_ids(db, ws.group_id, humans_only=True), 1)
    return split_exact(ws.monthly_price_minor, shares_bp(usage))


# ---- sponsors ------------------------------------------------------------------------------------------

def _payments():
    from agora.modules.payments import api as payments

    return payments


def add_sponsorship(db: Session, ws: Workspace, sponsor_id: str, beneficiary_id: str, max_monthly_minor: int) -> Sponsorship:
    groups.require_member(db, ws.group_id, sponsor_id)
    if not groups.is_member(db, ws.group_id, beneficiary_id):
        raise BadRequest("the beneficiary must be a member")
    if not isinstance(max_monthly_minor, int) or max_monthly_minor <= 0:
        raise BadRequest("cap must be a positive integer")
    s = Sponsorship(workspace_id=ws.id, sponsor_user_id=sponsor_id, beneficiary_user_id=beneficiary_id,
                    max_monthly_minor=max_monthly_minor)
    db.add(s)
    db.flush()
    audit(db, ws, "sponsorship_added", sponsor_id, {"beneficiary": beneficiary_id, "cap": max_monthly_minor})
    return s


def revoke_sponsorship(db: Session, ws: Workspace, sponsorship_id: str, actor_id: str) -> None:
    s = db.get(Sponsorship, sponsorship_id)
    if s is None or s.workspace_id != ws.id:
        raise NotFound("sponsorship not found")
    if s.sponsor_user_id != actor_id:
        groups.require_group_admin(db, ws.group_id, actor_id)
    s.active = False
    audit(db, ws, "sponsorship_revoked", actor_id, {"sponsorship_id": s.id})


def settle_sponsors(db: Session, ws: Workspace, actor_id: str) -> list[dict]:
    """Move each active sponsor's cover (the beneficiary's share, capped) into the group wallet, once per period."""
    groups.require_group_admin(db, ws.group_id, actor_id)
    from .lifecycle import ensure_wallet

    gw = ensure_wallet(db, ws)
    if gw is None:
        raise Conflict("payments are not available")
    pay = _payments()
    shares = usage_shares(db, ws) if (ws.billing_split or {}).get("mode") == "usage" else None
    if shares is None:
        from .service import member_shares

        shares = member_shares(db, ws)
    out = []
    for s in db.execute(select(Sponsorship).where(Sponsorship.workspace_id == ws.id,
                                                  Sponsorship.active.is_(True))).scalars():
        if not groups.is_member(db, ws.group_id, s.beneficiary_user_id):
            continue  # beneficiary left: nothing to cover
        amount = min(shares.get(s.beneficiary_user_id, 0), s.max_monthly_minor)
        if amount <= 0:
            continue
        sw = pay.get_or_create_wallet(db, "user", s.sponsor_user_id, ws.currency)["wallet_id"]
        key = f"workspace:{ws.id}:sponsor:{ws.billing_period}:{s.id}"
        ok = bool(pay.transfer_between_wallets(db, sw, gw, amount, f"Sponsor cover for workspace {ws.id[:8]}", key))
        out.append({"sponsorship_id": s.id, "amount_minor": amount, "ok": ok})
        audit(db, ws, "sponsor_settled", actor_id, {"sponsorship_id": s.id, "amount_minor": amount, "ok": ok})
    return out


# ---- pay-it-forward pool -------------------------------------------------------------------------------

def pool_wallet(db: Session, currency: str = "USD") -> str:
    return _payments().get_or_create_wallet(db, "pool", "workspaces", currency)["wallet_id"]


def pool_donate(db: Session, user_id: str, amount_minor: int, currency: str = "USD") -> bool:
    if not isinstance(amount_minor, int) or amount_minor <= 0:
        raise BadRequest("amount must be a positive integer")
    pay = _payments()
    uw = pay.get_or_create_wallet(db, "user", user_id, currency)["wallet_id"]
    import uuid

    return bool(pay.transfer_between_wallets(db, uw, pool_wallet(db, currency), amount_minor,
                                             "Donation to the workspace pay-it-forward pool",
                                             f"workspace-pool:donate:{user_id}:{uuid.uuid4().hex}"))


def pool_grant(db: Session, ws: Workspace, staff_id: str, amount_minor: int, reason: str) -> bool:
    """A human reviewer (staff) grants pool money to a group's wallet. Agora does not decide who qualifies."""
    if not isinstance(amount_minor, int) or amount_minor <= 0:
        raise BadRequest("amount must be a positive integer")
    from .lifecycle import ensure_wallet

    gw = ensure_wallet(db, ws)
    if gw is None:
        raise Conflict("payments are not available")
    key = f"workspace-pool:grant:{ws.id}:{ws.billing_period}"
    ok = bool(_payments().transfer_between_wallets(db, pool_wallet(db, ws.currency), gw, amount_minor,
                                                   "Pay-it-forward grant", key))
    audit(db, ws, "pool_grant", staff_id, {"amount_minor": amount_minor, "ok": ok, "reason": reason[:200]})
    return ok
