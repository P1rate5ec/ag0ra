"""The fake exam model works in dev/test and is refused in production."""
from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.core.errors import BadRequest
from agora.core.groups import create_group
from agora.modules.houseexam import service
from agora.modules.houseexam.runners import FakeRunner


def test_fake_runner_dev_only(db, make_user, monkeypatch):
    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    exam = service.create_exam(db, g.id, a.id, "Exam", ["fake"])
    assert isinstance(service.make_runner(db, exam, a.id, "fake"), FakeRunner)
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    try:
        with pytest.raises(BadRequest, match="dev and tests only"):
            service.make_runner(db, exam, a.id, "fake")
    finally:
        get_settings.cache_clear()
