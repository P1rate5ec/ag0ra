"""The one production path to the model (`agora.core.llm.get_llm()` is called only here).

Every call is checked, in order, against: the operator kill switch "agents" (tripwire), the provider policy
(confidential material only to a provider the operator confirmed as zero-retention), the rate limit, and the
budget of each scope it is charged to (owner, group, or the system budget for calls no person or group pays for),
reserved atomically before the call and settled after it (see `complete`). After the call one `Usage` row and one
audit row are written in their own short transaction: metadata only (purpose, tier, model, token counts), never
prompt or answer text. Callers keep untrusted text out of `system` (see `runtime.build_messages`).
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import event as sa_event
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from agora.core.db import get_engine
from agora.core.llm import FakeLLM, get_llm

from .models import Agent, BudgetCounter, Usage

log = logging.getLogger("agora.agents.gateway")

SYSTEM_SCOPE = ("system", "system")
SYSTEM_RATE_PER_MINUTE = 120  # per purpose, for calls without an agent or owner
SYSTEM_RATE_PER_HOUR = 2000
ZERO_RETENTION_ENV = "AGORA_LLM_ZERO_RETENTION"


class Paused(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=503, detail="paused by operator")


class ProviderRefused(HTTPException):
    def __init__(self, why: str) -> None:
        super().__init__(status_code=503, detail=f"AI provider policy: {why}")


def agents_paused(db: Session | None) -> bool:
    """True when the operator turned on the "agents" kill switch. A missing tripwire module means "off"."""
    if db is None:
        return False
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    switch_on = getattr(tw, "switch_on", None)
    return bool(switch_on(db, "agents")) if switch_on is not None else False


def require_not_paused(db: Session | None) -> None:
    if agents_paused(db):
        raise Paused()


def hosted_provider() -> bool:
    """True when the configured model is a real (hosted) provider rather than the in-memory fake."""
    return not isinstance(get_llm(), FakeLLM)


def check_provider_policy(confidential: bool) -> None:
    """Confidential member material (sealed secrets, unpublished questions) goes only to a hosted provider the
    operator has confirmed, by setting AGORA_LLM_ZERO_RETENTION=1, keeps no data and does not train on it."""
    if confidential and hosted_provider() and os.environ.get(ZERO_RETENTION_ENV) != "1":
        raise ProviderRefused("confidential material needs a provider confirmed as zero-retention")


def check_system_rate(db: Session, purpose: str) -> None:
    from .runtime import RateLimited, _now

    now = _now()
    cond = (Usage.owner_id.is_(None), Usage.group_id.is_(None), Usage.agent_id.is_(None), Usage.purpose == purpose)
    for window, cap in ((timedelta(minutes=1), SYSTEM_RATE_PER_MINUTE), (timedelta(hours=1), SYSTEM_RATE_PER_HOUR)):
        n = db.execute(select(func.count(Usage.id)).where(*cond, Usage.created_at >= now - window)).scalar_one()
        if n >= cap:
            raise RateLimited()


# ---- releasing the caller's connection during the model call (third-pass audit N22) --------------------------------
_WROTE = "agora_tx_wrote"  # Session.info flag: this transaction wrote or locked something


@sa_event.listens_for(Session, "after_transaction_end")
def _tx_end(session: Session, transaction) -> None:
    if transaction.parent is None:  # the root transaction ended (commit or rollback): nothing written any more
        session.info[_WROTE] = False


@sa_event.listens_for(Session, "after_flush")
def _tx_flushed(session: Session, flush_context) -> None:
    session.info[_WROTE] = True


@sa_event.listens_for(Session, "do_orm_execute")
def _tx_execute(state) -> None:
    stmt = state.statement
    if not state.is_select or getattr(stmt, "_for_update_arg", None) is not None:
        state.session.info[_WROTE] = True  # UPDATE/DELETE/INSERT/text() or SELECT ... FOR UPDATE: keep the connection


def release_connection(db: Session | None) -> bool:
    """End the caller's transaction before a slow model call when that is provably harmless: Postgres (not the shared
    SQLite test connection), no pending or flushed writes, no row lock, no savepoint. The read-only transaction is
    committed, which returns its pooled connection; the session opens a fresh one on its next use (expire_on_commit
    is off, so loaded objects stay usable). Returns True when released. A transaction that wrote keeps its
    connection (committing it here would commit half of the caller's work)."""
    if db is None or db.get_bind().dialect.name == "sqlite" or not db.in_transaction():
        return False
    if db.in_nested_transaction() or db.new or db.dirty or db.deleted or db.info.get(_WROTE, False):
        return False
    db.commit()
    return True


# ---- budget ledger (audit H5) ------------------------------------------------------------------------------------
@contextmanager
def _ledger(db: Session | None) -> Iterator[Session]:
    """A short transaction of its own for budget counters, usage and audit rows: it commits before the model call
    (reservation) and after it (settlement), so no row lock is held across the call and the charge survives a
    rollback of the caller's transaction. On SQLite with a caller session (tests, single-user dev) a SAVEPOINT in
    the caller's session is used instead: a second SQLite connection would block on the caller's write lock."""
    if db is not None and db.get_bind().dialect.name == "sqlite":
        with db.begin_nested():
            yield db
        return
    bind = db.get_bind() if db is not None else get_engine()
    shared = isinstance(getattr(bind, "pool", None), StaticPool)  # in-memory SQLite: one connection for everyone
    s = Session(bind=bind, expire_on_commit=False)
    try:
        yield s
        s.commit()
    except BaseException:
        s.commit() if shared else s.rollback()  # a rollback of the shared connection would undo the caller's work
        raise
    finally:
        s.close()


def _periods() -> tuple[str, str]:
    from .runtime import _now

    now = _now()
    return f"d:{now.date().isoformat()}", f"m:{now.strftime('%Y-%m')}"


def _counter_id(s: Session, scope_type: str, scope_id: str, period: str, seed: dict) -> str:
    cond = (BudgetCounter.scope_type == scope_type, BudgetCounter.scope_id == scope_id, BudgetCounter.period == period)
    found = s.scalar(select(BudgetCounter.id).where(*cond))
    if found:
        return found
    row = BudgetCounter(scope_type=scope_type, scope_id=scope_id, period=period, tokens=seed["tokens"], usd=seed["usd"])
    try:
        with s.begin_nested():
            s.add(row)
            s.flush()
    except IntegrityError:  # created concurrently
        return s.scalar(select(BudgetCounter.id).where(*cond))
    return row.id


def _adjust(s: Session, ids: list[str], tokens: int, usd: float) -> None:
    if ids and (tokens or usd):
        s.execute(update(BudgetCounter).where(BudgetCounter.id.in_(ids))
                  .values(tokens=BudgetCounter.tokens + tokens, usd=BudgetCounter.usd + usd)
                  .execution_options(synchronize_session=False))


def reserve(db: Session | None, limits: dict[tuple[str, str], dict], tokens: int, usd: float) -> list[str]:
    """Atomically reserve `tokens`/`usd` against every scope's daily and monthly limit (conditional UPDATE). Either
    every counter is charged or none is (BudgetExceeded). Returns the counter ids to settle later."""
    from . import runtime as rt

    day, month = _periods()
    applied: list[str] = []
    failed = ""
    with _ledger(db) as s:
        for scope_type, scope_id in sorted(limits):  # a fixed lock order: no deadlock between concurrent calls
            lim, used = limits[(scope_type, scope_id)], rt.usage_totals(s, scope_type, scope_id)
            for name, period, max_tok, max_usd, seed in (
                    ("daily", day, lim["daily_tokens"], lim["daily_usd"], used["day"]),
                    ("monthly", month, lim["monthly_tokens"], lim["monthly_usd"], used["month"])):
                cid = _counter_id(s, scope_type, scope_id, period, seed)
                res = s.execute(update(BudgetCounter)
                                .where(BudgetCounter.id == cid, BudgetCounter.tokens + tokens <= max_tok,
                                       BudgetCounter.usd + usd <= max_usd)
                                .values(tokens=BudgetCounter.tokens + tokens, usd=BudgetCounter.usd + usd)
                                .execution_options(synchronize_session=False))
                if res.rowcount != 1:
                    failed = f"{name} {scope_type} limit"
                    break
                applied.append(cid)
            if failed:
                break
        if failed:
            _adjust(s, applied, -tokens, -usd)
    if failed:
        raise rt.BudgetExceeded(failed)
    return applied


def _preflight(s: Session, purpose: str, scopes: list[tuple[str, str]], is_system: bool, agent: Agent | None,
               owner_id: str | None) -> dict[tuple[str, str], dict]:
    from . import runtime as rt

    require_not_paused(s)
    if is_system and agent is None:
        check_system_rate(s, purpose)
    else:
        rt.check_rate(s, agent.id if agent else None, owner_id)
    return {(t, i): rt.budget_for(s, t, i) for t, i in scopes}


def complete(db: Session | None, *, purpose: str, system: str, messages: list[dict[str, str]], tier: str = "standard",
             owner_id: str | None = None, group_id: str | None = None, agent: Agent | None = None,
             actor_id: str | None = None, max_tokens: int = 1024, confidential: bool = False) -> str:
    """Budget-checked, rate-limited, audited model call. Raises 503 when paused or refused by provider policy,
    429 when over budget or rate limit.

    Budget (audit H5): the estimated maximum (prompt estimate + max_tokens) is RESERVED atomically before the call
    in a short transaction of its own, then settled to the actual usage after it (or released if the call fails).
    The Usage and audit rows are written in that own transaction too, so they survive a rollback of the caller.
    `db=None` (callers handed no session: sealed referee runner, Field Verdict runner) uses fresh sessions for the
    kill switch, rate limit and budget, so those calls are budgeted too. The caller's own connection, when it has
    one, is released before the model call when its transaction wrote nothing (`release_connection`, third-pass
    N22); a transaction that wrote keeps it (we must not commit half of its work). No row lock is held across the
    call, and the model call itself is bounded by AGORA_LLM_TIMEOUT_SECONDS.
    """
    from . import runtime as rt

    tier = tier if tier in rt.TIERS else "standard"
    check_provider_policy(confidential)
    is_system = not owner_id and not group_id
    scopes = ([("owner", owner_id)] if owner_id else []) + ([("group", group_id)] if group_id else [])
    if is_system:
        scopes = [SYSTEM_SCOPE]
    if db is None:
        with _ledger(None) as s:
            limits = _preflight(s, purpose, scopes, is_system, agent, owner_id)
    else:
        limits = _preflight(db, purpose, scopes, is_system, agent, owner_id)
        release_connection(db)  # N22: no pooled connection is held for the ~minutes of the model call
    est_in = sum(len(m["content"]) for m in messages) // 4 + len(system) // 4
    est_tokens, est_usd = est_in + max_tokens, rt.estimate_cost(tier, est_in, max_tokens)
    counters = reserve(db, limits, est_tokens, est_usd)
    try:
        result = get_llm().complete(system, messages, max_tokens=max_tokens, tier=tier)
    except BaseException:
        with _ledger(db) as s:
            _adjust(s, counters, -est_tokens, -est_usd)
        raise
    cost = rt.estimate_cost(result.model if result.model in rt.PRICES else tier, result.input_tokens, result.output_tokens)
    with _ledger(db) as s:
        _adjust(s, counters, result.input_tokens + result.output_tokens - est_tokens, cost - est_usd)
        s.add(Usage(owner_id=owner_id, group_id=group_id, agent_id=agent.id if agent else None, purpose=purpose[:64],
                    model=result.model, input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                    cost_usd=cost))
        rt.audit(s, agent, "llm.call", actor_id=actor_id, group_id=group_id, owner_id=owner_id,
                 detail={"purpose": purpose, "tier": tier, "model": result.model, "system_budget": is_system,
                         "tokens": result.input_tokens + result.output_tokens, "unbound": db is None})
    return result.text.strip()
