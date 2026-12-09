"""Audit H5: the AI budget is reserved atomically before the call, settled after it, released on failure, and
applied to calls without a session (db=None). Concurrency is proven on Postgres in tests/pg/test_core_concurrency.py."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from agora.core import llm
from agora.core.db import session_factory
from agora.core.llm_anthropic import retries_setting, timeout_seconds
from agora.modules.agents import gateway
from agora.modules.agents import runtime as rt
from agora.modules.agents.models import AuditLog, BudgetCounter, Usage

MSG = [{"role": "user", "content": "hello " * 40}]


def _call(db, owner="u1", **kw):
    return gateway.complete(db, purpose="test.ledger", system="S", messages=MSG, owner_id=owner, **kw)


def test_counter_settles_to_actual_usage(db, fake_llm):
    _call(db)
    _call(db)
    used = rt.usage_totals(db, "owner", "u1")["day"]["tokens"]
    day = db.scalars(select(BudgetCounter).where(BudgetCounter.period.like("d:%"))).one()
    month = db.scalars(select(BudgetCounter).where(BudgetCounter.period.like("m:%"))).one()
    assert used > 0 and day.tokens == used and month.tokens == used


def test_reservation_counts_max_tokens_not_just_the_past(db, fake_llm):
    # 1000 tokens left today: a call that MAY use 1024 output tokens is refused before the model runs.
    rt.set_budget(db, "owner", "u1", daily_tokens=1000)
    with pytest.raises(rt.BudgetExceeded):
        _call(db, max_tokens=1024)
    assert fake_llm.calls == []
    assert _call(db, max_tokens=200)


def test_reservation_released_when_the_model_fails(db):
    class Boom:
        def complete(self, *a, **k):
            raise RuntimeError("provider down")

    llm.set_llm(Boom())
    with pytest.raises(RuntimeError):
        _call(db)
    assert db.scalar(select(func.coalesce(func.sum(BudgetCounter.tokens), 0))) == 0
    assert db.scalar(select(func.count(Usage.id))) == 0


def test_failed_scope_leaves_no_partial_reservation(db, fake_llm):
    rt.set_budget(db, "group", "g1", daily_tokens=10)
    with pytest.raises(rt.BudgetExceeded, match="group"):
        _call(db, group_id="g1")
    assert db.scalar(select(func.coalesce(func.sum(BudgetCounter.tokens), 0))) == 0


def test_counter_seeded_from_existing_usage(db, fake_llm):
    db.add(Usage(owner_id="u1", purpose="old", model="fake", input_tokens=900, output_tokens=0, cost_usd=0.0))
    db.commit()  # on Postgres the ledger runs in its own transaction and sees committed usage only
    rt.set_budget(db, "owner", "u1", daily_tokens=1500)
    with pytest.raises(rt.BudgetExceeded):
        _call(db, max_tokens=700)  # 900 already used + 700 reserved > 1500


def test_unbound_calls_are_budgeted_and_recorded(fake_llm):
    s = session_factory()()
    rt.set_budget(s, "system", "system", daily_tokens=50)
    s.commit()
    with pytest.raises(rt.BudgetExceeded):
        gateway.complete(None, purpose="referee.run", system="S", messages=MSG)
    assert fake_llm.calls == []
    rt.set_budget(s, "system", "system", daily_tokens=100_000)
    s.commit()
    assert gateway.complete(None, purpose="referee.run", system="S", messages=MSG)
    s.expire_all()
    assert s.scalar(select(func.count(Usage.id)).where(Usage.purpose == "referee.run")) == 1
    audit = s.scalars(select(AuditLog).where(AuditLog.action == "llm.call")).one()
    assert audit.detail["unbound"] is True
    s.close()


def test_llm_timeout_and_retries_from_env(monkeypatch):
    assert timeout_seconds() == 60.0 and retries_setting() == 2
    monkeypatch.setenv("AGORA_LLM_TIMEOUT_SECONDS", "20")
    monkeypatch.setenv("AGORA_LLM_MAX_RETRIES", "9")
    assert timeout_seconds() == 20.0 and retries_setting() == 5
