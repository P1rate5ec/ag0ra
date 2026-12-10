"""Kimi H4 (feed author cards respect per-field visibility) and H5 (block/teen checks fail closed)."""
import sys
import types

import pytest

from agora.modules.feed import service as feed
from agora.modules.profile import service as profile
from agora.modules.profile.schemas import ProfileIn
from tests.conftest import auth


def fake_module(monkeypatch, name, **fns):
    mod = types.ModuleType(name)
    for k, v in fns.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)
    parent, _, attr = name.rpartition(".")
    if parent in sys.modules:  # `from pkg import api` reads the package attribute once the real module was imported
        monkeypatch.setattr(sys.modules[parent], attr, mod, raising=False)


def _author(db, make_user, levels: dict[str, str]):
    u = make_user("Ann")
    profile.apply(db, u.id, ProfileIn(display_name="Dr Ann", fields=["Mycology"], career_stage="postdoc",
                                      visibility=levels))
    db.commit()  # on Postgres the API request runs on its own connection
    return u


def _card(client, me, social, author) -> dict:
    social.follow(me.mastodon_account_id, author.mastodon_account_id)
    social.post_status(author.mastodon_account_id, "a post")
    items = client.get("/v1/feed/home", headers=auth(me)).json()["items"]
    return next(i["author"] for i in items if i["author"]["user_id"] == author.id)


@pytest.mark.parametrize("level,connected,shown", [
    ("public", False, True), ("matches", False, False), ("matches", True, True),
    ("private", False, False), ("private", True, False),
])
def test_author_card_follows_field_visibility(client, db, social, make_user, monkeypatch, level, connected, shown):
    me = make_user("Me")
    a = _author(db, make_user, {"fields": level, "career_stage": level})
    fake_module(monkeypatch, "agora.modules.requests.api",
                are_connected=lambda db, x, y: connected and {x, y} == {me.id, a.id})
    card = _card(client, me, social, a)
    assert ("fields" in card) is shown and ("career_stage" in card) is shown
    if shown:
        assert card["fields"] == ["Mycology"] and card["career_stage"] == "postdoc"


def test_author_card_owner_sees_own_fields(db, make_user):
    a = _author(db, make_user, {"fields": "private"})
    assert feed._display(db, a, a.id)["fields"] == ["Mycology"]


def test_author_card_without_viewer_or_on_failure_is_minimal(db, make_user, monkeypatch):
    a = _author(db, make_user, {"fields": "public", "career_stage": "public"})
    assert feed._display(db, a) == {"user_id": a.id, "display_name": a.display_name}

    def boom(*_a, **_k):
        raise RuntimeError("db down")

    fake_module(monkeypatch, "agora.modules.profile.api", visible_profile=boom)
    assert feed._display(db, a, make_user().id) == {"user_id": a.id, "display_name": a.display_name}


def test_author_card_only_allowlisted_fields(db, make_user, monkeypatch):
    a = make_user("Ann")
    fake_module(monkeypatch, "agora.modules.profile.api", visible_profile=lambda db, u, v: {
        "user_id": u, "display_name": "N", "bio": "secret", "fields": ["F"], "links": {"x": "y"}})
    assert feed._display(db, a, "viewer") == {"user_id": a.id, "display_name": "N", "fields": ["F"]}


def _broken_moderation(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("moderation down")

    fake_module(monkeypatch, "agora.modules.moderation.api", blocked_ids=boom, is_blocked=boom,
                teen_pair_allowed=boom, muted_ids=lambda db, u: set(), muted_words=lambda db, u: [],
                text_is_muted=lambda w, t: False)


def test_block_and_teen_checks_fail_closed(client, db, social, make_user, monkeypatch):
    me, a = make_user("Me"), make_user("Ann")
    social.follow(me.mastodon_account_id, a.mastodon_account_id)
    social.post_status(a.mastodon_account_id, "a post")
    _broken_moderation(monkeypatch)
    assert feed._is_blocked(db, me.id, a.id) is True
    assert feed._teen_ok(db, me.id, a.id) is False
    r = client.get("/v1/feed/home", headers=auth(me))
    assert r.status_code == 503  # never shows a feed whose block list could not be read
    assert client.post(f"/v1/feed/follow/{a.id}", headers=auth(me)).status_code in (403, 404)


@pytest.mark.parametrize("error", [ModuleNotFoundError("No module named 'dep'", name="dep"),
                                   ImportError("cannot import name 'x'")])
def test_broken_moderation_import_fails_closed(db, make_user, monkeypatch, error):
    """A moderation module that is installed but fails to import (nested dependency) is a failure, not 'absent'."""
    me, a = make_user("Me"), make_user("Ann")

    def broken(name, *args, **kwargs):
        raise error

    monkeypatch.setattr(feed.importlib, "import_module", broken)
    assert feed._is_blocked(db, me.id, a.id) is True
    assert feed._teen_ok(db, me.id, a.id) is False
    with pytest.raises(Exception) as exc:
        feed._blocked(db, me.id)
    assert getattr(exc.value, "status_code", None) == 503


def test_absent_moderation_module_is_dev_only(db, make_user, monkeypatch):
    me, a = make_user("Me"), make_user("Ann")

    def missing(name, *args, **kwargs):
        raise ModuleNotFoundError(f"No module named '{name}'", name=name)

    monkeypatch.setattr(feed.importlib, "import_module", missing)
    assert feed._blocked(db, me.id) == set() and feed._is_blocked(db, me.id, a.id) is False
    assert feed._teen_ok(db, me.id, a.id) is True
    monkeypatch.setattr(feed, "get_settings", lambda: types.SimpleNamespace(is_production=True))
    assert feed._is_blocked(db, me.id, a.id) is True and feed._teen_ok(db, me.id, a.id) is False
