"""Backfill group-wallet deals funded BEFORE the internal escrow wallet existed (review finding, money #1).

Before Kimi C3, `_fund_from_group` CHARGED the group wallet (`wallet:<group> -> spend:general`, memo
"escrow <deal id>: <title>"). The new settlement rail (`walletrail`) pays every release/refund out of the deal's own
pool wallet `escrow_deal:<deal id>`, which for those deals is empty: every settlement failed forever with
"the group wallet does not hold enough funds".

For each funded `provider='group_wallet'` deal without an `escrow:<id>:fund` transfer this posts ONE balanced
ledger transaction (kind credit, operation `escrow_backfill:<id>`):
    wallet:<deal escrow wallet>  +X        spend:general  -X
where X is the deal's unsettled milestone total (the legacy charge already "spent" the full total; this moves the
part that is still owed back into the deal's escrow wallet). Idempotent: a deal with the backfill operation (or the
new-style fund transfer) is skipped.

Anything ambiguous is NOT guessed (Kimi: never auto-resolve ambiguous funding): the deal is QUARANTINED for staff:
`meta.legacy_funding = {status: "quarantined", reasons: [...]}`, an audit event `legacy_funding_quarantined`, and its
releasing milestones are marked `escalated` (so the payout reconcile stops re-driving them; staff resume them with
retry-payout after fixing the ledger by hand). Ambiguous = no or several legacy charges, a charge amount different
from the deal total, money already in the deal wallet, a group-wallet payout already `paid`, a milestone mid-payout
without group-wallet payout rows (legacy partner path), or nothing/too much unsettled.

Uses SQLAlchemy Core with only the columns named below (all exist at migration d9e0f1a2b3c4), so the migration
that runs it does not depend on later model changes. Admin/review script: `python -m agora.ops.escrow_legacy_backfill`
(dry run by default).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from agora.core.db import JSONType
from agora.core.ids import new_id

SETTLED = ("released", "refunded", "split")
SPEND = "spend:general"

_deals = sa.table("escrow_deals", sa.column("id"), sa.column("state"), sa.column("provider"),
                  sa.column("buyer_group_id"), sa.column("currency"), sa.column("total_minor"),
                  sa.column("meta", JSONType()), sa.column("updated_at"))
_ms = sa.table("escrow_milestones", sa.column("id"), sa.column("deal_id"), sa.column("amount_minor"),
               sa.column("state"), sa.column("payout", JSONType()), sa.column("updated_at"))
_events = sa.table("escrow_events", sa.column("id"), sa.column("deal_id"), sa.column("actor_id"), sa.column("action"),
                   sa.column("from_state"), sa.column("to_state"), sa.column("idem_key"), sa.column("data", JSONType()),
                   sa.column("created_at"), sa.column("updated_at"))
_payouts = sa.table("escrow_payouts", sa.column("deal_id"), sa.column("milestone_id"), sa.column("rail"),
                    sa.column("status"))
_wallets = sa.table("payments_wallets", sa.column("id"), sa.column("owner_kind"), sa.column("owner_id"),
                    sa.column("currency"), sa.column("custodian"), sa.column("version"),
                    sa.column("low_threshold_minor"), sa.column("grace_days"), sa.column("low_since"),
                    sa.column("grace_expired_notified"), sa.column("created_at"), sa.column("updated_at"))
_txns = sa.table("payments_transactions", sa.column("id"), sa.column("idempotency_key"), sa.column("scope"),
                 sa.column("kind"), sa.column("memo"), sa.column("source"), sa.column("currency"),
                 sa.column("amount_minor"), sa.column("operation"), sa.column("fingerprint"), sa.column("created_at"))
_entries = sa.table("payments_ledger_entries", sa.column("id"), sa.column("transaction_id"), sa.column("account"),
                    sa.column("wallet_id"), sa.column("amount_minor"), sa.column("currency"), sa.column("memo"),
                    sa.column("created_at"))


def _wallet(conn: Connection, kind: str, owner: str, currency: str) -> dict | None:
    row = conn.execute(sa.select(_wallets.c.id, _wallets.c.custodian).where(
        _wallets.c.owner_kind == kind, _wallets.c.owner_id == owner, _wallets.c.currency == currency.upper())).first()
    return {"id": row.id, "custodian": row.custodian} if row else None


def _balance(conn: Connection, wallet_id: str) -> int:
    return int(conn.execute(sa.select(sa.func.coalesce(sa.func.sum(_entries.c.amount_minor), 0))
                            .where(_entries.c.account == f"wallet:{wallet_id}")).scalar_one())


def _entries_of(conn: Connection, txn_id: str) -> list[tuple[str, int]]:
    return [(r.account, int(r.amount_minor)) for r in
            conn.execute(sa.select(_entries.c.account, _entries.c.amount_minor).where(_entries.c.transaction_id == txn_id))]


def _done(conn: Connection, deal_id: str) -> bool:
    return conn.execute(sa.select(_txns.c.id).where(sa.or_(
        _txns.c.operation == f"escrow_backfill:{deal_id}",
        sa.and_(_txns.c.kind == "transfer", _txns.c.idempotency_key == f"escrow:{deal_id}:fund")))).first() is not None


def assess(conn: Connection, deal: Any) -> tuple[int, list[str]]:
    """(amount to move into the deal wallet, reasons it is ambiguous). Reasons non-empty -> quarantine."""
    reasons: list[str] = []
    gw = _wallet(conn, "group", str(deal.buyer_group_id or ""), deal.currency)
    charges = [] if gw is None else list(conn.execute(
        sa.select(_txns.c.id, _txns.c.amount_minor, _txns.c.currency).where(
            _txns.c.kind == "charge", _txns.c.memo.like(f"escrow {deal.id}:%"))))
    mine = [c for c in charges if (f"wallet:{gw['id']}", -int(c.amount_minor)) in _entries_of(conn, c.id)] if gw else []
    if len(mine) != 1:
        reasons.append(f"{len(mine)} legacy group-wallet charges found for this deal (expected exactly 1)")
    else:
        c = mine[0]
        lines = sorted(_entries_of(conn, c.id))
        if int(c.amount_minor) != int(deal.total_minor) or str(c.currency).upper() != str(deal.currency).upper():
            reasons.append(f"legacy charge {c.amount_minor} {c.currency} differs from the deal total")
        if lines != sorted([(f"wallet:{gw['id']}", -int(deal.total_minor)), (SPEND, int(deal.total_minor))]):
            reasons.append("legacy charge is not a plain group wallet -> spend:general posting")
    dw = _wallet(conn, "pool", f"escrow_deal:{deal.id}", deal.currency)
    if dw is not None and _balance(conn, dw["id"]) != 0:
        reasons.append("the deal escrow wallet already holds money")
    payouts = list(conn.execute(sa.select(_payouts.c.milestone_id, _payouts.c.rail, _payouts.c.status)
                                .where(_payouts.c.deal_id == deal.id)))
    if any(p.rail == "group_wallet" and p.status == "paid" for p in payouts):
        reasons.append("a group-wallet payout of this deal is already paid")
    unsettled = 0
    for m in conn.execute(sa.select(_ms.c.id, _ms.c.amount_minor, _ms.c.state).where(_ms.c.deal_id == deal.id)):
        if m.state in SETTLED:
            continue
        if m.state in ("releasing", "payout_failed") and not any(
                p.milestone_id == m.id and p.rail == "group_wallet" for p in payouts):
            reasons.append(f"milestone {m.id} is {m.state} without group-wallet payout rows (legacy partner path)")
        unsettled += int(m.amount_minor)
    if not 0 < unsettled <= int(deal.total_minor):
        reasons.append(f"unsettled milestone total {unsettled} is not between 1 and the deal total")
    return unsettled, reasons


def _event(conn: Connection, deal_id: str, action: str, data: dict, now: datetime) -> None:
    key = f"{action}:{deal_id}"
    if conn.execute(sa.select(_events.c.id).where(_events.c.deal_id == deal_id, _events.c.idem_key == key)).first():
        return
    conn.execute(_events.insert().values(id=new_id(), deal_id=deal_id, actor_id=None, action=action, from_state=None,
                                         to_state=None, idem_key=key, data=data, created_at=now, updated_at=now))


def _post(conn: Connection, deal: Any, amount: int, now: datetime) -> str:
    from agora.modules.payments.ledger import _fingerprint

    group = _wallet(conn, "group", str(deal.buyer_group_id), deal.currency)
    dw = _wallet(conn, "pool", f"escrow_deal:{deal.id}", deal.currency)
    if dw is None:
        dw = {"id": new_id(), "custodian": (group or {}).get("custodian") or "fake"}
        conn.execute(_wallets.insert().values(id=dw["id"], owner_kind="pool", owner_id=f"escrow_deal:{deal.id}",
                                              currency=deal.currency.upper(), custodian=dw["custodian"], version=0,
                                              low_threshold_minor=0, grace_days=7, low_since=None,
                                              grace_expired_notified=False, created_at=now, updated_at=now))
    memo = f"escrow {deal.id}: legacy group funding moved into the deal escrow wallet"
    op = f"escrow_backfill:{deal.id}"
    lines = [(f"wallet:{dw['id']}", dw["id"], amount), (SPEND, None, -amount)]
    cur = deal.currency.upper()
    fp = _fingerprint("credit", cur, amount, memo, [(a, n) for a, _w, n in lines], op)
    txn = new_id()
    conn.execute(_txns.insert().values(id=txn, idempotency_key=f"escrow:{deal.id}:fund_backfill",
                                       scope=f"credit:{dw['id']}"[:96], kind="credit", memo=memo, source="backfill",
                                       currency=cur, amount_minor=amount, operation=op, fingerprint=fp, created_at=now))
    for account, wallet_id, n in lines:
        conn.execute(_entries.insert().values(id=new_id(), transaction_id=txn, account=account, wallet_id=wallet_id,
                                              amount_minor=n, currency=cur, memo=memo, created_at=now))
    return txn


def _quarantine(conn: Connection, deal: Any, reasons: list[str], now: datetime) -> None:
    meta = {**(deal.meta or {}), "legacy_funding": {"status": "quarantined", "reasons": reasons}}
    conn.execute(_deals.update().where(_deals.c.id == deal.id).values(meta=meta, updated_at=now))
    _event(conn, deal.id, "legacy_funding_quarantined", {"reasons": reasons}, now)
    for m in conn.execute(sa.select(_ms.c.id, _ms.c.payout).where(_ms.c.deal_id == deal.id,
                                                                  _ms.c.state == "releasing")).all():
        plan = {**(m.payout or {}), "escalated": True, "escalated_at": now.isoformat()}
        conn.execute(_ms.update().where(_ms.c.id == m.id).values(payout=plan, updated_at=now))


def backfill(conn: Connection, apply: bool = False, now: datetime | None = None) -> dict[str, list[dict]]:
    """Report (and with apply=True, write) the backfill. Writes in the caller's transaction."""
    now = now or datetime.now(UTC)
    funded = sa.select(_events.c.deal_id).where(_events.c.action == "funded")
    out: dict[str, list[dict]] = {"backfilled": [], "quarantined": [], "already_done": []}
    deals = conn.execute(sa.select(_deals).where(_deals.c.provider == "group_wallet", _deals.c.id.in_(funded))
                         .order_by(_deals.c.id)).all()
    for deal in deals:
        state = ((deal.meta or {}).get("legacy_funding") or {}).get("status")
        if _done(conn, deal.id) or state == "quarantined":
            out["already_done"].append({"deal_id": deal.id, "status": state or "funded"})
            continue
        amount, reasons = assess(conn, deal)
        if reasons:
            out["quarantined"].append({"deal_id": deal.id, "reasons": reasons})
            if apply:
                _quarantine(conn, deal, reasons, now)
            continue
        item: dict[str, Any] = {"deal_id": deal.id, "amount_minor": amount, "currency": deal.currency}
        if apply:
            item["transaction_id"] = _post(conn, deal, amount, now)
            meta = {**(deal.meta or {}), "legacy_funding": {"status": "backfilled", "amount_minor": amount,
                                                            "transaction_id": item["transaction_id"]}}
            conn.execute(_deals.update().where(_deals.c.id == deal.id).values(meta=meta, updated_at=now))
            _event(conn, deal.id, "legacy_funding_backfilled", {"amount_minor": amount}, now)
        out["backfilled"].append(item)
    return out
