"""Agent Allowance: a policy check that escrow/payments call before an agent-initiated deal. No money moves here."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow

from . import identity
from .models import Allowance, SpendRecord

MAX_AMOUNT = 10**12  # minor units; anything above is rejected as nonsense
MAX_LIMIT = 10**10


def _limit(v: object, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > MAX_LIMIT:
        raise BadRequest(f"{name} must be an integer between 0 and {MAX_LIMIT}")
    return v


def set_allowance(db: Session, owner_id: str, agent_id: str, *, per_tx_minor: int, per_day_minor: int, per_month_minor: int,
                  purposes: list[str], counterparties: list[str] | None = None, currency: str = "CAD", enabled: bool = True) -> Allowance:
    info = identity.resolve(db, agent_id)
    if info is None or info["owner_id"] != owner_id:
        raise NotFound("agent not found")
    tx, day, month = _limit(per_tx_minor, "per_tx_minor"), _limit(per_day_minor, "per_day_minor"), _limit(per_month_minor, "per_month_minor")
    if tx > day or day > month:
        raise BadRequest("limits must satisfy per_tx <= per_day <= per_month")
    purposes = sorted({str(p).strip()[:64] for p in purposes if str(p).strip()})
    row = db.execute(select(Allowance).where(Allowance.agent_id == agent_id)).scalar_one_or_none()
    if row is None:
        row = Allowance(agent_id=agent_id, owner_id=owner_id)
        db.add(row)
    row.per_tx_minor, row.per_day_minor, row.per_month_minor = tx, day, month
    row.purposes, row.currency, row.enabled = purposes, currency.upper()[:8], enabled
    row.counterparties = sorted({str(c) for c in counterparties}) if counterparties is not None else None
    db.flush()
    return row


def _window_sums(db: Session, agent_id: str, now: datetime) -> tuple[int, int]:
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month0 = day0.replace(day=1)

    def total(since: datetime) -> int:
        return int(db.execute(select(func.coalesce(func.sum(SpendRecord.amount_minor), 0)).where(
            SpendRecord.agent_id == agent_id, SpendRecord.released.is_(False), SpendRecord.created_at >= since)).scalar_one())

    return total(day0), total(month0)


def _needs_human(db: Session, info: dict, amount: int, purpose: str, cp: str, why: str) -> dict:
    appr_id = identity.pending_spend_approval(db, info, amount, purpose, cp, why)
    return {"allowed": False, "reason": why, "needs_human": True, "approval_id": appr_id}


def _deny(why: str) -> dict:
    return {"allowed": False, "reason": why, "needs_human": False}


def authorize_spend(db: Session, agent_id: str, amount_minor: int, purpose: str, counterparty_id: str | None,
                    approval_id: str | None = None) -> dict:
    """Policy check. On allow, the amount is reserved against the day and month windows (release with `release_spend`).

    Returns {"allowed", "reason", "needs_human", "spend_id"? , "approval_id"?}. Over the limit or outside the purposes, a pending
    human approval is created; after the owner approves it, call again with `approval_id` to proceed (single use).
    """
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        return _deny("amount must be an integer in minor units")
    if amount_minor <= 0:
        return _deny("amount must be positive")
    if amount_minor > MAX_AMOUNT:
        return _deny("amount is out of range")
    purpose, cp = str(purpose or "").strip()[:64], str(counterparty_id or "")[:64]
    info = identity.resolve(db, agent_id)
    if info is None or info["status"] != "active":
        return _deny("agent not found or revoked")
    owner = info["owner_id"]
    if not owner:
        return _deny("system agents cannot spend")
    if cp and identity.is_blocked(db, owner, cp):
        return _deny("counterparty not available")
    # Serialise concurrent checks per agent: the UPDATE takes the row lock on Postgres and the write lock on SQLite
    # before we read the window sums, so check-then-reserve cannot interleave.
    db.execute(update(Allowance).where(Allowance.agent_id == agent_id).values(updated_at=utcnow()))
    row = db.execute(select(Allowance).where(Allowance.agent_id == agent_id).with_for_update()).scalar_one_or_none()
    if approval_id:
        return _spend_with_approval(db, info, row, amount_minor, purpose, cp, approval_id)
    if row is None or not row.enabled:
        return _needs_human(db, info, amount_minor, purpose, cp, "no active allowance: a human must approve")
    now = utcnow()
    if purpose not in (row.purposes or []):
        return _needs_human(db, info, amount_minor, purpose, cp, "purpose not allowed: a human must approve")
    if row.counterparties is not None and cp not in row.counterparties:
        return _needs_human(db, info, amount_minor, purpose, cp, "counterparty not allowed: a human must approve")
    day, month = _window_sums(db, agent_id, now)
    if amount_minor > row.per_tx_minor:
        return _needs_human(db, info, amount_minor, purpose, cp, "above the per-transaction limit: a human must approve")
    if day + amount_minor > row.per_day_minor:
        return _needs_human(db, info, amount_minor, purpose, cp, "above the daily limit: a human must approve")
    if month + amount_minor > row.per_month_minor:
        return _needs_human(db, info, amount_minor, purpose, cp, "above the monthly limit: a human must approve")
    rec = SpendRecord(agent_id=agent_id, owner_id=owner, amount_minor=amount_minor, purpose=purpose, counterparty_id=cp)
    db.add(rec)
    db.flush()
    return {"allowed": True, "reason": "within allowance", "needs_human": False, "spend_id": rec.id}


def _spend_with_approval(db: Session, info: dict, row: Allowance | None, amount: int, purpose: str, cp: str, approval_id: str) -> dict:
    ok, why = identity.approved_spend(db, info, approval_id, amount, purpose, cp)
    if not ok:
        return _deny(why)
    if db.execute(select(SpendRecord.id).where(SpendRecord.approval_id == approval_id)).first():
        return _deny("approval already used")
    rec = SpendRecord(agent_id=info["agent_id"], owner_id=info["owner_id"], amount_minor=amount, purpose=purpose,
                      counterparty_id=cp, approval_id=approval_id)
    db.add(rec)
    db.flush()
    return {"allowed": True, "reason": "approved by the owner", "needs_human": False, "spend_id": rec.id}


def release_spend(db: Session, spend_id: str) -> bool:
    """The deal fell through: give the reserved amount back to the windows."""
    rec = db.get(SpendRecord, spend_id)
    if rec is None or rec.released:
        return False
    rec.released = True
    db.flush()
    return True


def get_allowance(db: Session, owner_id: str, agent_id: str) -> dict | None:
    row = db.execute(select(Allowance).where(Allowance.agent_id == agent_id, Allowance.owner_id == owner_id)).scalar_one_or_none()
    if row is None:
        return None
    day, month = _window_sums(db, agent_id, utcnow())
    return {"agent_id": agent_id, "currency": row.currency, "per_tx_minor": row.per_tx_minor, "per_day_minor": row.per_day_minor,
            "per_month_minor": row.per_month_minor, "purposes": row.purposes, "counterparties": row.counterparties,
            "enabled": row.enabled, "spent_today_minor": day, "spent_month_minor": month}
