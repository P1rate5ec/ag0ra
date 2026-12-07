"""Paper rooms always use the AI budget gateway when a db is given, even without a user."""
from __future__ import annotations

from agora.modules.paperrooms import llmgate


def test_gateway_used_without_user(db, monkeypatch):
    from agora.modules.agents import api as agents_api

    seen = []
    monkeypatch.setattr(agents_api, "ask_llm", lambda db_, owner, purpose, *a, **k: seen.append((owner, purpose)) or "ok")
    assert llmgate.ask(db, None, "paperrooms.summary", "SYS", [{"role": "user", "content": "x"}]) == "ok"
    assert seen == [(None, "paperrooms.summary")]


def test_no_direct_model_path_even_without_db(fake_llm, monkeypatch):
    """Without a session the call still goes through the gateway (unbound: policy + metadata log only)."""
    from agora.modules.agents import api as agents_api

    seen = []
    monkeypatch.setattr(agents_api, "ask_llm", lambda db_, owner, purpose, *a, **k: seen.append(db_) or "ok")
    assert llmgate.ask(None, None, "p", "SYS", [{"role": "user", "content": "hi"}]) == "ok"
    assert seen == [None] and fake_llm.calls == []
