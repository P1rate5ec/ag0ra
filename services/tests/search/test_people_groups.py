from agora.core import groups
from agora.modules.account import api as account_api
from agora.modules.moderation import api as mod_api
from agora.modules.moderation import service as mod_service
from agora.modules.profile.models import Profile
from agora.modules.search import service
from tests.conftest import auth


def _profile(db, user, **fields):
    vis = fields.pop("visibility", {})
    db.add(Profile(user_id=user.id, display_name=user.display_name, visibility=vis, agent_shareable={}, onboarding={},
                   **fields))
    db.commit()


def _ids(body, kind):
    return [r["id"] for r in body["results"] if r["type"] == kind]


def _no_safety_helpers(monkeypatch):
    for name in ("can_discover", "can_contact", "can_request"):
        monkeypatch.delattr(mod_api, name, raising=False)


def test_people_by_name_and_public_profile_text(client, db, make_user):
    me, ada, bob = make_user("Me"), make_user("Ada Lovelace"), make_user("Bob")
    _profile(db, bob, bio="I study coral reef ecology", visibility={"bio": "public"})
    r = client.get("/v1/search", params={"q": "ada", "type": "people"}, headers=auth(me))
    assert r.status_code == 200, r.text
    hit = r.json()["results"][0]
    assert hit["id"] == ada.id and hit["title"] == "Ada Lovelace" and hit["url"] == f"/profile/{ada.id}"
    assert set(hit) >= {"type", "id", "title", "snippet", "url", "score"}
    body = client.get("/v1/search", params={"q": "coral", "type": "people"}, headers=auth(me)).json()
    assert _ids(body, "people") == [bob.id] and "coral" in body["results"][0]["snippet"]


def test_hidden_profile_field_never_matches(client, db, make_user):
    me, bob = make_user("Me"), make_user("Bob")
    _profile(db, bob, bio="secret coral project")  # bio defaults to "matches" (connections only)
    body = client.get("/v1/search", params={"q": "coral", "type": "people"}, headers=auth(me)).json()
    assert body["results"] == []


def test_meaning_based_hits_are_merged_without_duplicates(client, db, make_user, monkeypatch):
    from agora.modules.matching import api as matching_api

    me, ada, cy = make_user("Me"), make_user("Ada"), make_user("Cy")
    monkeypatch.setattr(matching_api, "search_people",
                        lambda db, text, exclude_user_ids=(), limit=20, **kw: [{"user_id": ada.id, "score": 0.9, "why": "x"},
                                                                         {"user_id": cy.id, "score": 0.5, "why": "y"}])
    body = client.get("/v1/search", params={"q": "ada", "type": "people"}, headers=auth(me)).json()
    assert _ids(body, "people") == [ada.id, cy.id]


def test_blocked_both_ways_and_self_excluded(client, db, make_user):
    me, ann, amy = make_user("Me Ann"), make_user("Ann One"), make_user("Ann Two")
    mod_service.block(db, me.id, ann.id)
    mod_service.block(db, amy.id, me.id)
    db.commit()
    body = client.get("/v1/search", params={"q": "ann", "type": "people"}, headers=auth(me)).json()
    assert body["results"] == []


def test_email_lookup_needs_opt_in(client, db, make_user, monkeypatch):
    me, ada = make_user("Me"), make_user("Ada", email="ada@example.org")
    q = {"q": "ADA@example.org", "type": "people"}
    monkeypatch.delattr(account_api, "privacy_prefs", raising=False)
    assert client.get("/v1/search", params=q, headers=auth(me)).json()["results"] == []
    monkeypatch.setattr(account_api, "privacy_prefs", lambda db, uid: {"discoverable_by_email": False}, raising=False)
    assert client.get("/v1/search", params=q, headers=auth(me)).json()["results"] == []
    monkeypatch.setattr(account_api, "privacy_prefs", lambda db, uid: {"discoverable_by_email": True}, raising=False)
    assert _ids(client.get("/v1/search", params=q, headers=auth(me)).json(), "people") == [ada.id]
    # a partial address is not an email lookup and the address never matches as text
    assert client.get("/v1/search", params={"q": "example.org", "type": "people"}, headers=auth(me)).json()["results"] == []


def test_adult_finds_younger_member_only_in_a_shared_group(client, db, make_user, monkeypatch):
    _no_safety_helpers(monkeypatch)
    adult, teen = make_user("Grown Up"), make_user("Tess Young", adult_confirmed=False, age_checked=True)
    q = {"q": "tess", "type": "people"}
    assert client.get("/v1/search", params=q, headers=auth(adult)).json()["results"] == []
    other_teen = make_user("Other", adult_confirmed=False, age_checked=True)
    assert _ids(client.get("/v1/search", params=q, headers=auth(other_teen)).json(), "people") == [teen.id]
    groups.create_group(db, "Lab", adult.id, [teen.id])
    db.commit()
    assert _ids(client.get("/v1/search", params=q, headers=auth(adult)).json(), "people") == [teen.id]


def test_safety_helper_is_preferred_when_present(client, db, make_user, monkeypatch):
    _no_safety_helpers(monkeypatch)
    me, ada = make_user("Me"), make_user("Ada")
    monkeypatch.setattr(mod_api, "can_request", lambda db, a, b: (False, "nope"), raising=False)
    assert client.get("/v1/search", params={"q": "ada", "type": "people"}, headers=auth(me)).json()["results"] == []
    monkeypatch.setattr(mod_api, "can_discover", lambda db, a, b: True, raising=False)
    assert _ids(client.get("/v1/search", params={"q": "ada", "type": "people"}, headers=auth(me)).json(), "people") == [ada.id]


def test_groups_mine_and_discoverable_only(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    mine = groups.create_group(db, "Reef reading group", me.id)
    groups.create_group(db, "Reef secret lab", other.id)
    open_g = groups.create_group(db, "Reef open circle", other.id, meta={"discoverable": True})
    arch = groups.create_group(db, "Reef archive", other.id, meta={"discoverable": True})
    arch.status = "archived"
    db.commit()
    body = client.get("/v1/search", params={"q": "reef", "type": "groups"}, headers=auth(me)).json()
    got = {r["id"]: r for r in body["results"]}
    assert set(got) == {mine.id, open_g.id}
    assert got[mine.id]["member"] is True and got[open_g.id]["member"] is False
    assert got[mine.id]["url"] == f"/chats/{mine.id}"


def test_discoverable_group_of_blocked_creator_hidden(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    groups.create_group(db, "Reef open", other.id, meta={"discoverable": True})
    mod_service.block(db, other.id, me.id)
    db.commit()
    assert client.get("/v1/search", params={"q": "reef", "type": "groups"}, headers=auth(me)).json()["results"] == []


def test_rate_limit(client, db, make_user, monkeypatch):
    me = make_user("Me")
    monkeypatch.setattr(service, "RATE_LIMIT", 2)
    codes = [client.get("/v1/search", params={"q": "zz"}, headers=auth(me)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
