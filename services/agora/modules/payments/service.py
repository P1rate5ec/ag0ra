"""Low-balance detection with a grace period, and the daily sweep.

`check_wallet` is called after every ledger write through api.py and by `run_daily` (a worker/cron should
call `run_daily` once a day; there is no scheduler in core yet).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import ledger
from .models import Wallet

# Persisted/Redis form of the wallet events: ids plus the owner kind ("group" | "user"), which a consumer needs to
# interpret owner_id. Nothing else (no amounts, no names). See agora.core.events.minimize.
for _evt in ("payments.wallet_low", "payments.wallet_grace_expired"):
    events.register_persisted_fields(_evt, ("wallet_id", "owner_kind", "owner_id"))


def set_low_balance(db: Session, wallet_id: str, threshold_minor: int, grace_days: int = 7) -> None:
    if isinstance(threshold_minor, bool) or not isinstance(threshold_minor, int) or threshold_minor < 0:
        raise BadRequest("threshold_minor must be a non-negative integer")
    if not 0 <= grace_days <= 90:
        raise BadRequest("grace_days must be 0..90")
    w = ledger.get_wallet(db, wallet_id)
    w.low_threshold_minor, w.grace_days = threshold_minor, grace_days
    db.flush()
    check_wallet(db, wallet_id)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _recipients(db: Session, w: Wallet) -> list[str]:
    if w.owner_kind == "group":
        return groups.member_ids(db, w.owner_id, humans_only=True)
    if w.owner_kind == "user":
        return [w.owner_id]
    return []


def _payload(w: Wallet) -> dict:
    return {"wallet_id": w.id, "owner_kind": w.owner_kind, "owner_id": w.owner_id}


def check_wallet(db: Session, wallet_id: str, now: datetime | None = None) -> str:
    """Returns "ok" | "low" | "grace_expired". Publishes each transition once."""
    now = now or utcnow()
    w = ledger.get_wallet(db, wallet_id)
    if w.low_threshold_minor <= 0:
        return "ok"
    bal = ledger.balance(db, w.id)
    if bal >= w.low_threshold_minor:
        if w.low_since is not None:
            w.low_since, w.grace_expired_notified = None, False
            db.flush()
        return "ok"
    if w.low_since is None:
        w.low_since = now
        db.flush()
        events.publish(db, "payments.wallet_low", _payload(w))
        for uid in _recipients(db, w):
            notify(db, uid, "payments.wallet_low", "Wallet running low",
                   f"The wallet needs a top-up within {w.grace_days} days.", _payload(w))
        return "low"
    if now - _aware(w.low_since) >= timedelta(days=w.grace_days):
        if not w.grace_expired_notified:
            w.grace_expired_notified = True
            db.flush()
            events.publish(db, "payments.wallet_grace_expired", _payload(w))
            for uid in _recipients(db, w):
                notify(db, uid, "payments.wallet_grace_expired", "Wallet grace period ended",
                       "The grace period ended without a top-up.", _payload(w))
        return "grace_expired"
    return "low"


def run_daily(db: Session, now: datetime | None = None) -> dict:
    """Check every wallet with a threshold, open this month's contribution requests and send reminders."""
    from .splits import open_period_for_all, send_reminders

    now = now or utcnow()
    states: dict[str, int] = {}
    ids = db.execute(select(Wallet.id).where(Wallet.low_threshold_minor > 0)).scalars().all()
    for wid in ids:
        s = check_wallet(db, wid, now)
        states[s] = states.get(s, 0) + 1
    opened = open_period_for_all(db, now.strftime("%Y-%m"))
    reminded = send_reminders(db, now.strftime("%Y-%m"))
    return {"wallets": states, "contributions_opened": opened, "reminders_sent": reminded}
