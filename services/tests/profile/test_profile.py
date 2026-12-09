import sys
import types

from agora.core import events
from agora.modules.profile import api
from tests.conftest import auth


def fake_module(monkeypatch, name, **funcs):
    mod = types.ModuleType(name)
    for k, v in funcs.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)
    parent, _, child = name.rpartition(".")
    monkeypatch.setattr(sys.modules[parent], child, mod, raising=False)


def test_onboarding_flow(client, make_user):
    u = make_user("Ada")
    h = auth(u)
    st = client.get("/v1/profile/onboarding", headers=h).json()
    assert st["next_step"] == "basics" and st["completeness"] == 0
    r = client.put("/v1/profile/onboarding", headers=h, json={"step": "basics", "data": {"bio": "I study galaxies", "display_name": "Ada L"}})
    assert r.status_code == 200 and r.json()["next_step"] == "research"
    r = client.put("/v1/profile/onboarding", headers=h, json={"step": "research", "data": {"fields": ["Astrophysics"]}})
    assert r.json()["next_step"] == "goals"
    bad = client.put("/v1/profile/onboarding", headers=h, json={"step": "goals", "data": {"bio": "x"}})
    assert bad.status_code == 400
    client.put("/v1/profile/onboarding", headers=h, json={"step": "goals", "data": {"career_stage": "postdoc", "goals": ["mentor"]}})
    r = client.put("/v1/profile/onboarding", headers=h, json={"step": "open", "skip": True})
    assert r.json()["next_step"] is None and r.json()["completed"] is True
    assert client.get("/v1/profile/me", headers=h).json()["fields"] == ["Astrophysics"]


def test_patch_publishes_and_mirrors(client, make_user, db, chat, social):
    u = make_user("Ada")
    seen = []
    events.subscribe("profile.updated")(lambda d, p: seen.append(p))
    r = client.patch("/v1/profile/me", headers=auth(u), json={"bio": "Hello", "fields": ["Physics"], "visibility": {"bio": "private"}})
    assert r.status_code == 200 and seen and seen[0]["user_id"] == u.id
    (args, _), = chat.called("update_profile")
    # Audit N13: non-public values are sent blank (so an earlier public value is cleared), never left out.
    assert args[0] == u.zulip_user_id and args[1]["bio"] == "" and args[1]["research"] == ""
    (margs, _), = social.called("update_profile")
    assert margs[1]["note"] == ""


def test_validation(client, make_user):
    h = auth(make_user())
    assert client.patch("/v1/profile/me", headers=h, json={"links": {"scholar": "https://evil.example/x"}}).status_code == 422
    ok = client.patch("/v1/profile/me", headers=h, json={"links": {"scholar": "https://scholar.google.com/citations?user=1"}})
    assert ok.status_code == 200
    assert client.patch("/v1/profile/me", headers=h, json={"visibility": {"nope": "public"}}).status_code == 400


def test_visibility_and_block(client, make_user, monkeypatch, db):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    client.patch("/v1/profile/me", headers=auth(a), json={
        "bio": "bio", "fields": ["Physics"], "open_questions": ["why?"], "availability": "evenings", "topics": ["Aging"],
        "visibility": {"topics": "private"}})
    fake_module(monkeypatch, "agora.modules.requests.api", are_connected=lambda db, x, y: {x, y} == {a.id, b.id})
    fake_module(monkeypatch, "agora.modules.moderation.api", is_blocked=lambda db, x, y: {x, y} == {a.id, c.id}, check_text=lambda t: (True, []))
    pc = client.get(f"/v1/profile/{a.id}", headers=auth(b)).json()
    assert pc["open_questions"] == ["why?"] and pc["availability"] == "evenings" and "topics" not in pc
    other = make_user("D")
    po = client.get(f"/v1/profile/{a.id}", headers=auth(other)).json()
    assert "fields" not in po and "bio" not in po and "open_questions" not in po and "availability" not in po
    assert client.get(f"/v1/profile/{a.id}", headers=auth(c)).status_code == 404
    assert "topics" in client.get(f"/v1/profile/{a.id}", headers=auth(a)).json()


def test_followers_level(client, make_user, db, social):
    a, b = make_user("A"), make_user("B")
    client.patch("/v1/profile/me", headers=auth(a), json={"bio": "x", "visibility": {"bio": "followers"}})
    assert "bio" not in client.get(f"/v1/profile/{a.id}", headers=auth(b)).json()
    social.follow(b.mastodon_account_id, a.mastodon_account_id)
    assert client.get(f"/v1/profile/{a.id}", headers=auth(b)).json()["bio"] == "x"


def test_api_text_agent_export_delete(client, make_user, db):
    u = make_user("A")
    client.patch("/v1/profile/me", headers=auth(u), json={
        "bio": "cells", "fields": ["Biology"], "open_questions": ["secret idea"],
        "visibility": {"open_questions": "private"}, "agent_shareable": {"availability": True, "fields": True}, "availability": "mon"})
    db.expire_all()
    text = api.profile_text(db, u.id)
    assert "cells" in text and "secret idea" not in text
    assert api.get_profile(db, u.id)["fields"] == ["Biology"]
    ag = api.agent_profile(db, u.id)
    assert ag["fields"] == ["Biology"] and ag["availability"] == "mon" and "open_questions" not in ag
    assert api.export_user_data(db, u.id)["profile"]["bio"] == "cells"
    events.publish(db, "user.deleted", {"user_id": u.id})
    assert api.get_profile(db, u.id) is None


def test_taxonomy(client, make_user):
    h = auth(make_user())
    items = client.get("/v1/profile/taxonomy?kind=methods&q=bayes", headers=h).json()["items"]
    assert items == ["Bayesian inference"]
    assert client.get("/v1/profile/taxonomy?kind=zzz", headers=h).status_code == 400


def test_chosen_display_name_is_the_account_name(client, make_user, db):
    """LIVE-051: the name set in onboarding is what matching, requests and groups show (they read User)."""
    from agora.core.models import User

    u = make_user("Keycloak Name")
    r = client.put("/v1/profile/onboarding", headers=auth(u), json={"step": "basics", "data": {"display_name": " Ada L "}})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(User, u.id).display_name == "Ada L"
    client.patch("/v1/profile/me", headers=auth(u), json={"display_name": ""})
    db.expire_all()
    assert db.get(User, u.id).display_name == "Ada L"  # an empty name never blanks the account name
