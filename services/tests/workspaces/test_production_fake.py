"""The fake server provider is refused in production (dev auth is off there, so the route is called directly)."""
from __future__ import annotations

import pytest

from agora.core.auth import Principal
from agora.core.config import get_settings
from agora.core.errors import Forbidden
from agora.modules.workspaces import router as ws_router


def test_fake_provider_refused_in_production(db, monkeypatch):
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    body = ws_router.CreateIn(region="ewr", plan="small", template="python", admin_keys=[], provider="fake")
    try:
        with pytest.raises(Forbidden, match="dev and tests only"):
            ws_router.create("g1", body, db, Principal(user_id="u1", roles=set(), is_agent=False), None)
    finally:
        get_settings.cache_clear()
