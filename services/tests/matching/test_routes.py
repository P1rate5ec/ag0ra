from agora.core.models import EventLog
from agora.modules.matching import api
from agora.modules.matching.models import Outcome
from tests.conftest import auth
from tests.matching.fixtures import BIOLOGIST, ECONOMIST, PHYSICIST


def _setup(db, make_user, world):
    phys, bio, econ = make_user("Phys"), make_user("Bio"), make_user("Econ")
    for u, p in ((phys, PHYSICIST), (bio, BIOLOGIST), (econ, ECONOMIST)):
        world.profiles[u.id] = p
        api.refresh_fingerprint(db, u.id)
    db.commit()
    return phys, bio, econ


def test_suggestions_save_skip_saved_flow(client, db, make_user, world):
    phys, bio, econ = _setup(db, make_user, world)
    r = client.get("/v1/matching/suggestions", headers=auth(phys))
    assert r.status_code == 200
    items = r.json()["items"]
    assert items[0]["user_id"] == bio.id and items[0]["why"]

    assert client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(phys)).status_code == 200
    assert client.post(f"/v1/matching/suggestions/{econ.id}/skip", headers=auth(phys)).status_code == 200
    saved = client.get("/v1/matching/saved", headers=auth(phys)).json()["items"]
    assert [s["user_id"] for s in saved] == [bio.id]
    assert "light-sheet" in saved[0]["why"]
    # saved and skipped people no longer appear as suggestions
    ids = [i["user_id"] for i in client.get("/v1/matching/suggestions", headers=auth(phys)).json()["items"]]
    assert bio.id not in ids and econ.id not in ids
    kinds = sorted(o.kind for o in db.query(Outcome).filter(Outcome.user_id == phys.id))
    assert kinds == ["save", "skip"]
    assert db.query(Outcome).filter(Outcome.kind == "save").one().features["cross"] == 1.0


def test_requires_auth_and_human(client, db, make_user, world):
    phys, bio, _ = _setup(db, make_user, world)
    assert client.get("/v1/matching/suggestions").status_code == 401
    bot = make_user("bot", is_agent=True, owner_user_id=phys.id)
    assert client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(bot)).status_code == 403
    assert client.post("/v1/matching/collision/opt-in", headers=auth(bot)).status_code == 403
    assert client.get("/v1/matching/suggestions", headers=auth(bot)).json() == {"items": []}


def test_save_self_unknown_or_blocked_rejected(client, db, make_user, world):
    phys, bio, _ = _setup(db, make_user, world)
    assert client.post(f"/v1/matching/suggestions/{phys.id}/save", headers=auth(phys)).status_code == 400
    assert client.post("/v1/matching/suggestions/nope/save", headers=auth(phys)).status_code == 404
    world.block(bio.id, phys.id)
    assert client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(phys)).status_code == 404


def test_saved_hides_later_blocked(client, db, make_user, world):
    phys, bio, _ = _setup(db, make_user, world)
    client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(phys))
    world.block(bio.id, phys.id)
    assert client.get("/v1/matching/saved", headers=auth(phys)).json()["items"] == []


def test_events_rebuild_and_record_outcomes(db, make_user, world):
    from agora.core import events

    phys, bio, _ = _setup(db, make_user, world)
    world.profiles[phys.id] = dict(PHYSICIST, fields=["Physics", "Optics"])
    events.publish(db, "profile.updated", {"user_id": phys.id})
    assert api.fields_of(db, phys.id) == {"physics", "optics"}
    world.works[phys.id] = [{"title": "t", "abstract": "a", "topics": [{"name": "x", "field": "Chemistry"}]}]
    events.publish(db, "integrations.synced", {"user_id": phys.id})
    assert "chemistry" in api.fields_of(db, phys.id)

    events.publish(db, "interview.rated", {"rater_id": phys.id, "other_id": bio.id, "good_fit": True})
    events.publish(db, "interview.rated", {"rater_id": bio.id, "other_id": phys.id, "good_fit": False})
    events.publish(db, "request.created", {"from_user_id": phys.id, "to_user_id": bio.id})
    events.publish(db, "request.accepted", {"from_user_id": phys.id, "to_user_id": bio.id})
    got = sorted((o.user_id == phys.id, o.kind) for o in db.query(Outcome))
    assert got == [(False, "fit_bad"), (False, "request_accepted"), (True, "fit_good"), (True, "request_sent")]
    assert db.query(EventLog).filter(EventLog.type == "matching.fingerprint_updated").count() >= 3


def test_export_and_user_deleted(client, db, make_user, world):
    from agora.core import events

    phys, bio, _ = _setup(db, make_user, world)
    client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(phys))
    client.post("/v1/matching/collision/opt-in", headers=auth(phys))
    data = api.export_user_data(db, phys.id)
    assert data["saved"] == [bio.id] and data["collision_opt_in"] is True
    assert data["fingerprint"]["fields"] == ["physics"]
    assert data["outcomes"][0]["kind"] == "save"

    events.publish(db, "user.deleted", {"user_id": bio.id})
    assert api.fingerprint_vector(db, bio.id) is None
    assert api.export_user_data(db, phys.id)["saved"] == []
    assert db.query(Outcome).filter(Outcome.other_id == bio.id).count() == 0


def test_headline_uses_only_visible_fields(client, db, make_user, world):
    """Review #19: Suggestion.headline was never returned."""
    phys, bio, _ = _setup(db, make_user, world)
    world.visible[bio.id] = {"career_stage": "postdoc", "fields": ["Biology", "Optics", "Extra"]}
    items = client.get("/v1/matching/suggestions", headers=auth(phys)).json()["items"]
    assert next(i for i in items if i["user_id"] == bio.id)["headline"] == "Postdoc · Biology, Optics"
    client.post(f"/v1/matching/suggestions/{bio.id}/save", headers=auth(phys))
    assert client.get("/v1/matching/saved", headers=auth(phys)).json()["items"][0]["headline"] == "Postdoc · Biology, Optics"
    world.visible[bio.id] = None
    assert client.get("/v1/matching/saved", headers=auth(phys)).json()["items"][0]["headline"] == ""
