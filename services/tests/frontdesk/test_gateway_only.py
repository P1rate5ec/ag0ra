"""Front Desk reaches the model only through the agents gateway: without it there is no model call at all."""
from __future__ import annotations

import sys

import pytest

from agora.modules.frontdesk import asking


def test_no_direct_model_fallback(db, fake_llm, monkeypatch):
    msgs = [{"role": "user", "content": "q"}]
    assert asking._call_llm(db, "u", msgs).startswith("[fake-llm]")  # via the gateway
    monkeypatch.setitem(sys.modules, "agora.modules.agents.api", None)
    import agora.modules.agents as agents_pkg

    monkeypatch.delattr(agents_pkg, "api", raising=False)
    n = len(fake_llm.calls)
    with pytest.raises(ImportError):
        asking._call_llm(db, "u", msgs)
    assert len(fake_llm.calls) == n
