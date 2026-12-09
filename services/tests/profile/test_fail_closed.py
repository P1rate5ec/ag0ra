"""Kimi H5: minor and block checks in profile visibility fail closed; absent moderation is a dev-only mode."""
import sys
import types

import pytest

from agora.modules.profile import api, service
from agora.modules.profile.schemas import ProfileIn


def _adult_with_profile(db, make_user):
    u = make_user("Ann", age_checked=True, adult_confirmed=True)
    service.apply(db, u.id, ProfileIn(display_name="Ann", fields=["Physics"], languages=["en"], timezone="UTC"))
    return u


def _broken(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("moderation down")

    mod = types.ModuleType("agora.modules.moderation.api")
    mod.is_minor = boom  # type: ignore[attr-defined]
    mod.is_blocked = boom  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agora.modules.moderation.api", mod)


def test_runtime_failure_hides_profile_and_uses_minor_defaults(db, make_user, monkeypatch):
    a, viewer = _adult_with_profile(db, make_user), make_user("V")
    assert api.visible_profile(db, a.id, None)["languages"] == ["en"]  # healthy: adult, public basics
    _broken(monkeypatch)
    assert service._is_minor(db, a.id) is True
    assert service.defaults_for(service.get_row(db, a.id)) == service.MINOR_DEFAULT_VISIBILITY
    assert api.visible_profile(db, a.id, None) is None  # treated as a younger member: hidden from signed-out
    assert api.visible_profile(db, a.id, viewer.id) is None  # cannot tell whether blocked: hidden
    assert api.visible_profile(db, a.id, a.id)["fields"] == ["Physics"]  # the owner still sees their own


@pytest.mark.parametrize("error", [ModuleNotFoundError("No module named 'dep'", name="dep"),
                                   ImportError("cannot import name 'is_minor'")])
def test_broken_import_fails_closed(db, make_user, monkeypatch, error):
    a, viewer = _adult_with_profile(db, make_user), make_user("V")

    def broken(name, *args, **kwargs):
        raise error

    monkeypatch.setattr(service.importlib, "import_module", broken)
    assert service._is_minor(db, a.id) is True
    assert service._blocked(db, a.id, viewer.id) is True


def test_absent_moderation_module_only_outside_production(db, make_user, monkeypatch):
    a, viewer = _adult_with_profile(db, make_user), make_user("V")

    def missing(name, *args, **kwargs):
        raise ModuleNotFoundError(f"No module named '{name}'", name=name)

    monkeypatch.setattr(service.importlib, "import_module", missing)
    assert service._is_minor(db, a.id) is False and service._blocked(db, a.id, viewer.id) is False
    monkeypatch.setattr(service, "get_settings", lambda: types.SimpleNamespace(is_production=True))
    assert service._is_minor(db, a.id) is True and service._blocked(db, a.id, viewer.id) is True
