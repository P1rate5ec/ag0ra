"""Audit M13 (groups): without the moderation module, block and text checks refuse (503) instead of passing."""
import sys
import types

import pytest
from fastapi import HTTPException

from agora.modules.groups import service


def test_missing_moderation_fails_closed(db, make_user, monkeypatch):
    a, b = make_user(), make_user()
    pkg = types.ModuleType("agora.modules.moderation")
    pkg.__path__ = []
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", pkg)
    monkeypatch.delitem(sys.modules, "agora.modules.moderation.api", raising=False)
    with pytest.raises(HTTPException) as e:
        service.is_blocked(db, a.id, b.id)
    assert e.value.status_code == 503
    with pytest.raises(HTTPException):
        service.create_group(db, a.id, "name")
