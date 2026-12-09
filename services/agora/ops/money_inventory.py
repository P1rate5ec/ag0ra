"""Kimi Phase 0 item 5: export ambiguous money state for manual reconciliation. READ ONLY: nothing is replayed,
retried, released or refunded; the session is rolled back (and read-only on Postgres).

    python -m agora.ops.money_inventory --out inventory.json      # staff, against the production database

Sections (each independent; a missing table is reported under "errors", not fatal):
- ledger: unbalanced transactions, transactions without entries, idempotency keys whose stored operation differs
  from the record that used the key (paid checkouts, group-wallet escrow payouts): the C1 signature.
- checkouts: pending ones (outcome unknown at the provider), paid ones without their ledger credit.
- escrow: deals in a state where money may be held or moving, milestones in "releasing", payouts not settled,
  payouts escalated to staff (re-driven too often), legacy group-wallet deals quarantined by the backfill.
- governance: deals bound to a funding vote that is not a passed `escrow_fund` vote.
- lifecycle: erasures in progress, failed or pending erasure steps.
- side_effects: dead letters, and pending money side effects (escrow.*, payments.*) including held ones.
- event_outbox: dead events.
Only ids, states, amounts, currencies, kinds and times are exported: no names, emails, memos or free text.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

SETTLED_DEAL_STATES = {"draft", "proposed", "accepted", "cancelled", "released", "closed", "refunded"}
OPEN_PAYOUT_STATES = ("requested", "sending", "pending", "failed", "reversed")
MONEY_KINDS = ("escrow.", "payments.", "lookthenpay.")


def _t(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def _ledger(db: Session) -> dict[str, Any]:
    from agora.modules.payments.models import Checkout, LedgerEntry, LedgerTransaction

    sums = dict(db.execute(select(LedgerEntry.transaction_id, func.sum(LedgerEntry.amount_minor))
                           .group_by(LedgerEntry.transaction_id)).all())
    unbalanced, empty = [], []
    for t in db.scalars(select(LedgerTransaction)):
        row = {"id": t.id, "key": t.idempotency_key, "kind": t.kind, "amount_minor": t.amount_minor,
               "currency": t.currency, "created_at": _t(t.created_at)}
        if t.id not in sums:
            empty.append(row)
        elif int(sums[t.id] or 0) != 0:
            unbalanced.append({**row, "entries_sum": int(sums[t.id])})
    collisions = []
    for c in db.scalars(select(Checkout).where(Checkout.status.in_(("paid", "refunded")))):
        txn = db.scalar(select(LedgerTransaction).where(LedgerTransaction.idempotency_key == f"checkout:{c.id}"))
        if txn is not None and (txn.kind != "credit" or txn.amount_minor != c.amount_minor
                                or txn.currency.upper() != c.currency.upper()):
            collisions.append({"key": txn.idempotency_key, "record": "checkout", "record_id": c.id,
                               "expected": ["credit", c.amount_minor, c.currency],
                               "stored": [txn.kind, txn.amount_minor, txn.currency]})
    return {"unbalanced_transactions": unbalanced, "transactions_without_entries": empty,
            "idempotency_collisions": collisions + _payout_collisions(db)}


def _payout_collisions(db: Session) -> list[dict[str, Any]]:
    from agora.modules.escrow.models import EscrowPayout
    from agora.modules.payments.models import LedgerTransaction

    out = []
    for p in db.scalars(select(EscrowPayout).where(EscrowPayout.rail == "group_wallet", EscrowPayout.status == "paid")):
        txns = list(db.scalars(select(LedgerTransaction).where(LedgerTransaction.idempotency_key.like(f"%{p.key}%"))))
        if not txns:
            out.append({"key": p.key, "record": "escrow_payout", "record_id": p.id, "problem": "paid without ledger posting"})
        for txn in txns:
            if txn.amount_minor not in (p.amount_minor, p.fee_minor) or txn.currency.upper() != p.currency.upper():
                out.append({"key": txn.idempotency_key, "record": "escrow_payout", "record_id": p.id,
                            "expected": [p.amount_minor, p.currency], "stored": [txn.kind, txn.amount_minor, txn.currency]})
    return out


def _checkouts(db: Session) -> dict[str, Any]:
    from agora.modules.payments.models import Checkout, LedgerTransaction

    pending, missing = [], []
    for c in db.scalars(select(Checkout).where(Checkout.status.in_(("pending", "paid")))):
        row = {"id": c.id, "provider": c.provider, "has_provider_ref": bool(c.provider_ref), "status": c.status,
               "amount_minor": c.amount_minor, "currency": c.currency, "wallet_id": c.wallet_id,
               "created_at": _t(c.created_at)}
        if c.status == "pending":
            pending.append(row)
        elif c.amount_minor > 0 and db.scalar(select(LedgerTransaction.id).where(
                LedgerTransaction.idempotency_key == f"checkout:{c.id}")) is None:
            missing.append(row)
    return {"pending_unknown_outcome": pending, "paid_without_credit": missing}


def _escrow(db: Session) -> dict[str, Any]:
    from agora.modules.escrow.models import EscrowDeal, EscrowMilestone, EscrowPayout

    deals = [{"id": d.id, "state": d.state, "rail": d.rail, "currency": d.currency, "total_minor": d.total_minor,
              "provider": d.provider, "has_hold_ref": bool(d.hold_ref), "buyer_group_id": d.buyer_group_id,
              "group_vote_id": d.group_vote_id, "updated_at": _t(d.updated_at)}
             for d in db.scalars(select(EscrowDeal).where(EscrowDeal.state.not_in(SETTLED_DEAL_STATES)))]
    releasing = [{"id": m.id, "deal_id": m.deal_id, "amount_minor": m.amount_minor, "state": m.state,
                  "updated_at": _t(m.updated_at)}
                 for m in db.scalars(select(EscrowMilestone).where(EscrowMilestone.state == "releasing"))]
    payouts = [{"id": p.id, "deal_id": p.deal_id, "milestone_id": p.milestone_id, "rail": p.rail, "op": p.op,
                "status": p.status, "provider_status": p.provider_status, "has_provider_ref": bool(p.provider_ref),
                "amount_minor": p.amount_minor, "fee_minor": p.fee_minor, "currency": p.currency,
                "attempt": p.attempt, "updated_at": _t(p.updated_at)}
               for p in db.scalars(select(EscrowPayout).where(EscrowPayout.status.in_(OPEN_PAYOUT_STATES)))]
    escalated = [{"id": m.id, "deal_id": m.deal_id, "state": m.state, "redrives": (m.payout or {}).get("redrives", 0),
                  "escalated_at": (m.payout or {}).get("escalated_at")}
                 for m in db.scalars(select(EscrowMilestone).where(EscrowMilestone.state == "releasing"))
                 if (m.payout or {}).get("escalated")]
    quarantined = [{"id": d.id, "reasons": ((d.meta or {}).get("legacy_funding") or {}).get("reasons", [])}
                   for d in db.scalars(select(EscrowDeal).where(EscrowDeal.provider == "group_wallet"))
                   if ((d.meta or {}).get("legacy_funding") or {}).get("status") == "quarantined"]
    return {"deals_holding_or_moving_money": deals, "milestones_releasing": releasing, "payouts_unsettled": payouts,
            "payouts_escalated_to_staff": escalated, "legacy_funding_quarantined": quarantined}


def _governance(db: Session) -> dict[str, Any]:
    from agora.modules.escrow.models import EscrowDeal
    from agora.modules.governance.models import GovProposal

    out = []
    for d in db.scalars(select(EscrowDeal).where(EscrowDeal.group_vote_id.is_not(None))):
        p = db.get(GovProposal, d.group_vote_id)
        if p is None or p.action != "escrow_fund" or p.status != "passed" or p.group_id != d.buyer_group_id:
            out.append({"deal_id": d.id, "proposal_id": d.group_vote_id, "deal_state": d.state,
                        "proposal_action": p.action if p else None, "proposal_status": p.status if p else None})
    return {"deals_with_questionable_funding_vote": out}


def _lifecycle(db: Session) -> dict[str, Any]:
    from agora.modules.account.models import AccountErasure, AccountErasureStep

    erasures = [{"id": e.id, "user_id": e.user_id, "source": e.source, "status": e.status,
                 "created_at": _t(e.created_at)}
                for e in db.scalars(select(AccountErasure).where(AccountErasure.status != "complete"))]
    steps = [{"erasure_id": s.erasure_id, "step": s.step, "kind": s.kind, "status": s.status, "attempts": s.attempts,
              "error": s.error} for s in db.scalars(select(AccountErasureStep)
                                                     .where(AccountErasureStep.status.in_(("failed", "pending"))))]
    return {"erasures_incomplete": erasures, "erasure_steps_open": steps}


def _side_effects(db: Session) -> dict[str, Any]:
    from agora.core.sideeffects import SideEffect

    def row(s: SideEffect) -> dict[str, Any]:
        return {"id": s.id, "kind": s.kind, "key": s.key, "status": s.status, "attempts": s.attempts,
                "last_error": s.last_error, "created_at": _t(s.created_at)}

    dead = [row(s) for s in db.scalars(select(SideEffect).where(SideEffect.status == "dead"))]
    money = [row(s) for s in db.scalars(select(SideEffect).where(SideEffect.status == "pending"))
             if s.kind.startswith(MONEY_KINDS)]
    return {"dead_letters": dead, "money_pending_or_held": money}


def _event_outbox(db: Session) -> dict[str, Any]:
    from agora.core.models import EventOutbox

    return {"dead": [{"id": r.id, "event_id": r.event_id, "type": r.type, "attempts": r.attempts,
                      "last_error": r.last_error, "created_at": _t(r.created_at)}
                     for r in db.scalars(select(EventOutbox).where(EventOutbox.status == "dead"))]}


SECTIONS: dict[str, Callable[[Session], dict[str, Any]]] = {
    "ledger": _ledger, "checkouts": _checkouts, "escrow": _escrow, "governance": _governance,
    "lifecycle": _lifecycle, "side_effects": _side_effects, "event_outbox": _event_outbox}


def collect(db: Session) -> dict[str, Any]:
    """The inventory. Never writes: each section runs in a savepoint that is rolled back."""
    from agora.core import release
    from agora.core.ids import utcnow

    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))
    out: dict[str, Any] = {"generated_at": utcnow().isoformat(), "commit_sha": release.release_sha(),
                           "read_only": True, "errors": {}}
    for name, fn in SECTIONS.items():
        nested = db.begin_nested()
        try:
            out[name] = fn(db)
        except Exception as exc:  # noqa: BLE001 - a missing module/table: report it, keep going
            out["errors"][name] = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            nested.rollback()
    out["counts"] = {f"{s}.{k}": len(v) for s, sec in out.items() if isinstance(sec, dict) and s != "errors"
                     for k, v in sec.items() if isinstance(v, list)}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export ambiguous money state (read only) for reconciliation")
    parser.add_argument("--out", default="-", help="file to write (default: stdout)")
    args = parser.parse_args(argv)
    from agora.core.db import session_factory
    from agora.main import load_modules

    load_modules()
    db = session_factory()()
    try:
        data = collect(db)
    finally:
        db.rollback()
        db.close()
    blob = json.dumps(data, indent=1, sort_keys=True, default=str)
    if args.out == "-":
        sys.stdout.write(blob + "\n")
    else:
        with open(args.out, "w") as fh:
            fh.write(blob + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
