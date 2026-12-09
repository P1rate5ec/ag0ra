"""Third-pass audit N4 (PoCs B1, B2): matching and people search must not reveal private profile fields, and a member
who hid everything must not be found. Real profile module (no fakes for visibility); SQLite + hashing embedder."""
from __future__ import annotations

from agora.modules.matching import api as matching_api
from agora.modules.matching.fingerprint import INDEX_VERSION, get_fingerprint
from agora.modules.matching.models import Fingerprint
from tests.conftest import auth

SECRET_METHOD = "gain-of-function assay"
SECRET_TOPIC = "h5n1 transmissibility"
ALL_PRIVATE = {f: "private" for f in ("bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions",
                                       "languages")}


def _profile(client, u, **kw) -> None:
    r = client.patch("/v1/profile/me", json=kw, headers=auth(u))
    assert r.status_code == 200, r.text


def _setup(client, db, make_user):
    alice, bob = make_user("Alice Attacker"), make_user("Bob Target")
    # Bob: methods private; topics and open questions at the default ("matches": used for matching, shown to connections)
    _profile(client, bob, bio="hello", languages=["english"], methods=[SECRET_METHOD], topics=[SECRET_TOPIC],
             open_questions=["secret quantum gravity"], visibility={"methods": "private"})
    # Alice probes by putting the guessed values on her own profile
    _profile(client, alice, bio="probe", languages=["english"], methods=[SECRET_METHOD, "pcr"], topics=[SECRET_TOPIC, "x"])
    for u in (alice, bob):
        matching_api.refresh_fingerprint(db, u.id)
    db.commit()
    return alice, bob


def _dump(obj) -> str:
    return str(obj).lower()


def test_private_and_hidden_fields_never_named_to_a_stranger(client, db, make_user):
    alice, bob = _setup(client, db, make_user)
    fp = get_fingerprint(db, bob.id)
    assert SECRET_METHOD not in (fp.methods or [])  # private: not even stored for matching
    sugg = client.get("/v1/matching/suggestions", headers=auth(alice)).json()["items"]
    card = next(i for i in sugg if i["user_id"] == bob.id)  # matching still works on matches-level fields
    assert card["shared_methods"] == [] and card["shared_topics"] == []
    for word in ("gain-of-function", "h5n1", "transmissibility", "quantum", "gravity", "secret"):
        assert word not in card["why"].lower()
    feed = client.get("/v1/feed/suggestions", headers=auth(alice)).json()
    assert "h5n1" not in _dump(feed) and "gain-of-function" not in _dump(feed)
    hits = matching_api.search_people(db, "h5n1 transmissibility gain-of-function", [alice.id], viewer_id=alice.id,
                                      basis="matching")
    assert any(h["user_id"] == bob.id for h in hits)  # still a match (topics are matches-level)
    assert all("h5n1" not in h["why"] and "gain" not in h["why"] for h in hits)


def test_typed_search_cannot_confirm_hidden_attributes(client, db, make_user):
    alice, bob = _setup(client, db, make_user)
    body = client.get("/v1/search", params={"q": "quantum gravity", "type": "people"}, headers=auth(alice)).json()
    assert all(r["id"] != bob.id for r in body["results"])  # before the fix Bob was returned (score 0.277)
    assert all(h["user_id"] != bob.id for h in matching_api.search_people(db, "quantum gravity", viewer_id=alice.id))


def test_member_who_hid_everything_is_not_indexed_or_found(client, db, make_user):
    carol, alice = make_user("Carol"), make_user("Alice")
    _profile(client, carol, bio="classified hypersonic glide vehicle", methods=["scramjet"], visibility=ALL_PRIVATE)
    matching_api.refresh_fingerprint(db, carol.id)
    db.commit()
    fp = get_fingerprint(db, carol.id)
    assert fp is not None and fp.vector is None and fp.public_vector is None and fp.keywords == []
    body = client.get("/v1/search", params={"q": "hypersonic", "type": "people"}, headers=auth(alice)).json()
    assert all(r["id"] != carol.id for r in body["results"])
    assert matching_api.search_people(db, "hypersonic scramjet") == []  # system (matching basis) callers too


def test_public_fields_are_still_found_and_explained(client, db, make_user):
    """Quality: what a member made public keeps working for strangers, and is named in the why line."""
    alice, dana = make_user("Alice"), make_user("Dana")
    _profile(client, dana, bio="Coral reef ecologist", methods=["eDNA metabarcoding"], visibility={"bio": "public",
                                                                                                   "methods": "public"})
    matching_api.refresh_fingerprint(db, dana.id)
    db.commit()
    hits = matching_api.search_people(db, "eDNA metabarcoding of reefs", viewer_id=alice.id)
    assert hits and hits[0]["user_id"] == dana.id and "edna metabarcoding" in hits[0]["why"]


def test_connection_sees_matches_level_explanations(client, db, make_user, monkeypatch):
    """Fields at "matches" are named to connections (what the level promises), never to strangers."""
    alice, bob = _setup(client, db, make_user)
    from agora.modules.requests import api as req

    monkeypatch.setattr(req, "are_connected", lambda db, a, b: {a, b} == {alice.id, bob.id})
    from agora.modules.matching import ranking, service

    viewer, other = get_fingerprint(db, alice.id), get_fingerprint(db, bob.id)
    card = service.card(db, viewer, other, bob, ranking.features(viewer, other), 0.5)
    assert card["shared_topics"] == [SECRET_TOPIC] and card["shared_methods"] == []  # method is private: never


def test_making_a_field_private_reindexes_at_once(client, db, make_user):
    alice, erin = make_user("Alice"), make_user("Erin")
    _profile(client, erin, bio="Seismic tomography of subduction zones", visibility={"bio": "public"})
    matching_api.refresh_fingerprint(db, erin.id)
    db.commit()
    assert matching_api.search_people(db, "seismic tomography", viewer_id=alice.id)[0]["user_id"] == erin.id
    _profile(client, erin, visibility={"bio": "private"})  # profile.updated -> fingerprint refresh
    db.expire_all()
    assert get_fingerprint(db, erin.id).public_vector is None
    assert matching_api.search_people(db, "seismic tomography", viewer_id=alice.id) == []


def test_reindex_job_rebuilds_old_rows(client, db, make_user):
    _alice, bob = _setup(client, db, make_user)
    fp = get_fingerprint(db, bob.id)
    fp.index_version, fp.methods, fp.public_vector = 1, [SECRET_METHOD], None  # what a pre-N4 row looked like
    db.commit()
    assert matching_api.reindex_stale(db)["reindexed"] >= 1
    fp = db.query(Fingerprint).filter_by(user_id=bob.id).one()
    assert fp.index_version == INDEX_VERSION and SECRET_METHOD not in fp.methods
