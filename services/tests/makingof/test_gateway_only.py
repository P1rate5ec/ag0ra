"""Making Of reaches the model only through the agents gateway: without it there is no model call at all."""
from __future__ import annotations

import sys

import pytest

from agora.modules.makingof import service


def test_no_direct_model_fallback(db, fake_llm, monkeypatch):
    items = [{"ref": "e1", "id": "x", "at": "2026-01-01", "who": None, "label": "t", "private": False, "owner_id": None}]
    assert service._call_llm(db, "u", "g", items).startswith("[fake-llm]")  # via the gateway
    monkeypatch.setitem(sys.modules, "agora.modules.agents.api", None)  # import now raises ImportError
    import agora.modules.agents as agents_pkg

    monkeypatch.delattr(agents_pkg, "api", raising=False)
    n = len(fake_llm.calls)
    with pytest.raises(ImportError):
        service._call_llm(db, "u", "g", items)
    assert len(fake_llm.calls) == n
