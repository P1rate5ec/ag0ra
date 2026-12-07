import json
from datetime import UTC, datetime, timedelta

import pytest

from agora.core import events
from agora.core.models import GroupMember
from agora.modules.folklore import api, service
from agora.modules.folklore.models import Review, Statement
from agora.modules.integrations.models import IntegrationWork
from tests.conftest import auth

TEXT = "Most grids need glow discharge for twice as long as the manual says before ice is usable."


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_FOLKLORE", "1")


def _work(db, user, n, keys=(), doi=None, topic="cryo-em"):
    db.add(IntegrationWork(user_id=user.id, source="openalex", external_id=f"W{user.id}{n}", doi=doi or f"10.9/{user.id}/{n}",
                           title="A structure", topics=[{"name": topic, "field": "structural biology"}],
                           coauthor_keys=list(keys), created_at=datetime.now(UTC)))
    db.commit()


@pytest.fixture
def world(db, make_user):
    sub = make_user("Sub Mitter", orcid="0000-0000-0000-0099")
    _work(db, sub, 1)
    insiders = [make_user(f"Insider {i}") for i in range(7)]
    for i, u in enumerate(insiders):
        _work(db, u, 1)
    coauthor = make_user("Co Author")
    _work(db, coauthor, 1, keys=["0000-0000-0000-0099"])
    groupmate = make_user("Group Mate")
    _work(db, groupmate, 1)
    db.add(GroupMember(group_id="g1", user_id=sub.id))
    db.add(GroupMember(group_id="g1", user_id=groupmate.id))
    outsider = make_user("Out Sider")
    _work(db, outsider, 1, topic="ornithology")
    db.commit()
    return {"sub": sub, "insiders": insiders, "coauthor": coauthor, "groupmate": groupmate, "outsider": outsider}


def _submit(client, user, text=TEXT, scope="cryo-EM", kind="method"):
    return client.post("/v1/folklore/statements", json={"scope_kind": kind, "scope_name": scope, "text": text},
                       headers=auth(user))


def _vote_all(client, users, choice):
    for u in users:
        revs = client.get("/v1/folklore/reviews", headers=auth(u)).json()
        assert len(revs) == 1, revs
        assert client.post(f"/v1/folklore/reviews/{revs[0]['review_id']}", json={"vote": choice}, headers=auth(u)).status_code == 200


def _maint(client, make_user):
    mod = make_user("Mod")
    return client.post("/v1/folklore/admin/maintenance", headers=auth(mod, "moderator")).json()


def test_flag_off(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_FOLKLORE", "0")
    r = client.get("/v1/folklore/entries", headers=auth(make_user()))
    assert r.status_code == 404 and r.json() == {"detail": "feature not enabled"}


@pytest.mark.parametrize("text", [
    "Dr. Smith always rejects papers that use this method without controls.",
    "Everyone knows Jane Doe never shares her plasmids with other groups.",
    "Never trust Miller's lab results on this method, they skip controls.",
    "Ask @jdoe before you book the microscope, they hoard the slots.",
])
def test_named_individuals_rejected(client, world, text):
    r = _submit(client, world["sub"], text=text)
    assert r.status_code == 400 and "named individuals" in r.json()["detail"]


def test_organisation_level_text_allowed():
    assert not service.names_individual("The National Institute reviews take six months in practice.")
    assert not service.names_individual(TEXT)


def test_non_insider_cannot_submit(client, world):
    assert _submit(client, world["outsider"]).status_code == 403


def test_full_flow_blind_and_independent(client, world, db, make_user):
    r = _submit(client, world["sub"])
    assert r.status_code == 201 and r.json()["status"] == "pending"
    sid = r.json()["id"]
    asked = {rv.reviewer_id for rv in db.query(Review).filter_by(statement_id=sid)}
    assert asked == {u.id for u in world["insiders"]}  # not submitter, co-author, group mate or outsider
    revs = client.get("/v1/folklore/reviews", headers=auth(world["insiders"][0])).json()
    blob = json.dumps(revs)
    assert world["sub"].id not in blob
    assert set(revs[0]) == {"review_id", "scope", "text", "reconfirm"}
    _vote_all(client, world["insiders"][:5], "confirm")
    assert client.get("/v1/folklore/entries", headers=auth(world["outsider"])).json() == []  # batch only
    _maint(client, make_user)
    entries = client.get("/v1/folklore/entries?scope_name=cryo-em", headers=auth(world["outsider"])).json()
    assert len(entries) == 1 and entries[0]["confirmations"] == "5-9"
    blob = json.dumps(entries)
    for u in [world["sub"], *world["insiders"]]:
        assert u.id not in blob and u.display_name not in blob
    mine = client.get("/v1/folklore/statements/mine", headers=auth(world["sub"])).json()
    assert mine[0]["status"] == "visible" and "reviewer" not in json.dumps(mine)


def test_tied_confirmers_count_once(client, world, db, make_user):
    sid = _submit(client, world["sub"]).json()["id"]
    a, b = world["insiders"][0], world["insiders"][1]
    db.add(GroupMember(group_id="g2", user_id=a.id))
    db.add(GroupMember(group_id="g2", user_id=b.id))
    db.commit()
    _vote_all(client, world["insiders"][:5], "confirm")
    _maint(client, make_user)
    assert db.get(Statement, sid).status == "pending" and db.get(Statement, sid).confirm_count == 4


def test_disputes_block(client, world, db, make_user):
    sid = _submit(client, world["sub"]).json()["id"]
    _vote_all(client, world["insiders"][:5], "confirm")
    _vote_all(client, world["insiders"][5:7], "dispute")
    _maint(client, make_user)
    assert db.get(Statement, sid).status == "visible"  # 2/7 < 0.34
    extra = db.query(Review).filter_by(statement_id=sid, reviewer_id=world["insiders"][0].id).one()
    extra.vote = "dispute"
    db.commit()
    _maint(client, make_user)
    assert db.get(Statement, sid).status == "stale"


def test_decay_and_reconfirm(client, world, db, make_user):
    sid = _submit(client, world["sub"]).json()["id"]
    _vote_all(client, world["insiders"][:5], "confirm")
    _maint(client, make_user)
    for rv in db.query(Review).filter_by(statement_id=sid, vote="confirm"):
        rv.voted_at = datetime.now(UTC) - timedelta(days=400)
    db.commit()
    _maint(client, make_user)
    assert db.get(Statement, sid).status == "stale"
    assert client.get("/v1/folklore/entries", headers=auth(world["outsider"])).json() == []
    revs = client.get("/v1/folklore/reviews", headers=auth(world["insiders"][0])).json()
    assert revs[0]["reconfirm"] is True
    _vote_all(client, world["insiders"][:5], "confirm")
    _maint(client, make_user)
    assert db.get(Statement, sid).status == "visible"


def test_report_hide_takedown(client, world, db, make_user):
    sid = _submit(client, world["sub"]).json()["id"]
    _vote_all(client, world["insiders"][:5], "confirm")
    _maint(client, make_user)
    for _ in range(3):
        u = make_user()
        assert client.post(f"/v1/folklore/entries/{sid}/report", json={"reason": "defamatory"}, headers=auth(u)).json() == {"reported": True}
    assert db.get(Statement, sid).status == "hidden"
    mod = make_user()
    assert client.post(f"/v1/folklore/admin/statements/{sid}", json={"action": "takedown"}, headers=auth(world["sub"])).status_code == 403
    r = client.post(f"/v1/folklore/admin/statements/{sid}", json={"action": "takedown"}, headers=auth(mod, "moderator"))
    assert r.json()["status"] == "taken_down"


def test_identical_404s(client, world, db, make_user):
    sid = _submit(client, world["sub"]).json()["id"]
    rid = db.query(Review).filter_by(statement_id=sid).first().id
    stranger = make_user()
    a = client.post(f"/v1/folklore/reviews/{rid}", json={"vote": "confirm"}, headers=auth(stranger))
    b = client.post("/v1/folklore/reviews/nope", json={"vote": "confirm"}, headers=auth(stranger))
    assert a.status_code == b.status_code == 404 and a.json() == b.json()
    c = client.post(f"/v1/folklore/entries/{sid}/report", json={}, headers=auth(stranger))  # pending, not visible
    d = client.post("/v1/folklore/entries/nope/report", json={}, headers=auth(stranger))
    assert c.json() == d.json() == {"detail": "not found"}
    e = client.post(f"/v1/folklore/statements/{sid}/withdraw", headers=auth(stranger))
    assert e.json() == {"detail": "not found"}


def test_export_and_user_deleted(client, world, db):
    sid = _submit(client, world["sub"]).json()["id"]
    _vote_all(client, world["insiders"][:1], "confirm")
    assert api.export_user_data(db, world["sub"].id)["statements"][0]["id"] == sid
    assert api.export_user_data(db, world["insiders"][0].id)["votes"][0]["vote"] == "confirm"
    events.publish(db, "user.deleted", {"user_id": world["sub"].id})
    db.commit()
    assert api.export_user_data(db, world["sub"].id)["statements"] == []
    assert db.query(Review).filter_by(statement_id=sid).count() == 0
