"""deps degrade gracefully when another module is missing, and work against whatever real modules exist."""
from agora.modules.matching import deps, service


def test_missing_modules_give_safe_fallbacks(db, monkeypatch):
    monkeypatch.setattr(deps, "_api", lambda name: None)
    assert deps.get_profile(db, "x") is None
    assert deps.profile_text(db, "x") == ""
    assert deps.visible_profile(db, "x", "y") is None
    assert deps.works_for(db, "x") == []
    assert deps.blocked_ids(db, "x") == set()
    assert deps.is_blocked(db, "x", "y") is False
    assert deps.connected_or_pending(db, "x") == set()
    assert deps.has_pending(db, "x", "y") is False
    assert deps.are_connected(db, "x", "y") is False


def test_real_modules_smoke(db, make_user):
    a, b = make_user("A"), make_user("B")
    # no profiles or works yet: cold start returns nothing and never raises
    assert service.suggestions(db, a.id) == []
    assert service.search_people(db, "microscopy", exclude_user_ids=[b.id]) == []
