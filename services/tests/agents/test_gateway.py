"""The LLM gateway: kill switch, provider policy, system budget, audit metadata without content."""
from __future__ import annotations

import sys
import types

import pytest
from sqlalchemy import select

from agora.core import llm
from agora.modules.agents import api as agents_api
from agora.modules.agents import gateway
from agora.modules.agents import runtime as rt
from agora.modules.agents.models import AuditLog, Usage

MSG = [{"role": "user", "content": "SECRET-CONTENT-123"}]


def _tripwire(monkeypatch, on: bool):
    fake = types.SimpleNamespace(switch_on=lambda db_, name: on and name == "agents")
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", fake)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", types.SimpleNamespace(api=fake))


def test_kill_switch_refuses_before_model(db, fake_llm, monkeypatch):
    _tripwire(monkeypatch, True)
    with pytest.raises(gateway.Paused) as e:
        agents_api.ask_llm(db, "u1", "test.p", "SYS", MSG)
    assert e.value.status_code == 503 and e.value.detail == "paused by operator" and fake_llm.calls == []
    _tripwire(monkeypatch, False)
    assert agents_api.ask_llm(db, "u1", "test.p", "SYS", MSG)


def test_system_call_charged_to_system_budget_and_audited_without_content(db, fake_llm):
    agents_api.ask_llm(db, None, "paperrooms.summary", "SYS", MSG)
    u = db.execute(select(Usage)).scalar_one()
    assert u.owner_id is None and u.group_id is None
    assert rt.usage_totals(db, "system", "system")["day"]["tokens"] > 0
    a = db.execute(select(AuditLog).where(AuditLog.action == "llm.call")).scalar_one()
    assert a.detail["system_budget"] is True and "SECRET-CONTENT-123" not in str(a.detail)
    rt.set_budget(db, "system", "system", daily_tokens=1)
    with pytest.raises(rt.BudgetExceeded):
        agents_api.ask_llm(db, None, "paperrooms.summary", "SYS", MSG)


def test_owner_call_not_charged_to_system(db, fake_llm):
    agents_api.ask_llm(db, "u1", "test.p", "SYS", MSG)
    assert rt.usage_totals(db, "system", "system")["day"]["tokens"] == 0
    assert rt.usage_totals(db, "owner", "u1")["day"]["tokens"] > 0


def test_provider_policy_for_confidential_material(db, monkeypatch):
    class Hosted:  # stands in for a real hosted provider (not the in-memory fake)
        def __init__(self) -> None:
            self.calls: list = []

        def complete(self, system, messages, max_tokens=1024, tier="standard"):
            self.calls.append(system)
            return llm.LLMResult(text="ok", model="hosted-test")

    hosted = Hosted()
    llm.set_llm(hosted)
    monkeypatch.delenv(gateway.ZERO_RETENTION_ENV, raising=False)
    with pytest.raises(gateway.ProviderRefused):
        agents_api.ask_llm(db, None, "referee.run", "SYS", MSG, confidential=True)
    assert hosted.calls == []
    agents_api.ask_llm(db, None, "x", "SYS", MSG)  # non-confidential is fine
    monkeypatch.setenv(gateway.ZERO_RETENTION_ENV, "1")
    agents_api.ask_llm(db, None, "referee.run", "SYS", MSG, confidential=True)
    assert len(hosted.calls) == 2


def test_untrusted_text_stays_out_of_system(db, fake_llm):
    agents_api.ask_llm(db, "u1", "test.p", "FIXED", [{"role": "user", "content": agents_api.wrap_untrusted("x", "evil")}])
    call = fake_llm.calls[-1]
    assert "evil" not in call["system"] and call["system"].startswith(rt.STANDING_RULES) and call["system"].endswith("FIXED")
    agents_api.ask_llm(db, "u1", "test.p", "FIXED", MSG, standing_rules=False)
    assert fake_llm.calls[-1]["system"] == "FIXED"
