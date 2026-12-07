from datetime import timedelta

import pytest

from agora.core import groups
from agora.core.ids import utcnow
from agora.modules.manyhands import api as mh_api
from agora.modules.manyhands.models import MHStudy
from tests.conftest import auth

SCHEMA = {"fields": {"temp_c": {"type": "number", "min": 0, "max": 100}, "arm": {"type": "enum", "values": ["a", "b"]}}}


@pytest.fixture
def world(db, make_user):
    prop = make_user("Prop")
    labs = []
    for i in range(3):
        u = make_user(f"Rep{i}")
        g = groups.create_group(db, f"Lab {chr(67 - i)}", u.id)  # Lab C, B, A
        labs.append((u, g))
    db.commit()
    return prop, labs


def mk(client, prop, **kw):
    body = {"title": "Does X boil at Y", "protocol": "Heat 10 ml to boiling, record.", "data_schema": SCHEMA,
            "deadline": (utcnow() + timedelta(days=5)).isoformat(), "target_labs": 3, **kw}
    r = client.post("/v1/manyhands/studies", json=body, headers=auth(prop))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def frozen(client, prop, **kw):
    sid = mk(client, prop, **kw)
    r = client.post(f"/v1/manyhands/studies/{sid}/freeze", headers=auth(prop))
    assert r.status_code == 200, r.text
    return sid, r.json()


def test_freeze_seals_and_blocks_edits(client, world):
    prop, _ = world
    sid, v = frozen(client, prop)
    assert v["status"] == "recruiting" and len(v["protocol_hash"]) == 64 and v["seal_id"]
    assert client.patch(f"/v1/manyhands/studies/{sid}", json={"protocol": "new"}, headers=auth(prop)).status_code == 409


def test_cannot_freeze_without_deadline_and_draft_hidden(client, world, make_user):
    prop, _ = world
    r = client.post("/v1/manyhands/studies", json={"title": "t", "protocol": "p", "data_schema": SCHEMA}, headers=auth(prop))
    sid = r.json()["id"]
    assert client.post(f"/v1/manyhands/studies/{sid}/freeze", headers=auth(prop)).status_code == 400
    other = make_user("Other")
    assert client.get(f"/v1/manyhands/studies/{sid}", headers=auth(other)).status_code == 404
    assert client.post(f"/v1/manyhands/studies/{sid}/freeze", headers=auth(other)).status_code == 404


def test_join_requires_matching_terms_and_membership(client, world, make_user):
    prop, labs = world
    sid, v = frozen(client, prop)
    (u, g) = labs[0]
    body = {"group_id": g.id, "terms_hash": "0" * 64, "signed_name": "Rep Zero"}
    assert client.post(f"/v1/manyhands/studies/{sid}/join", json=body, headers=auth(u)).status_code == 400
    body["terms_hash"] = v["terms_hash"]
    outsider = make_user("Out")
    assert client.post(f"/v1/manyhands/studies/{sid}/join", json=body, headers=auth(outsider)).status_code == 403
    assert client.post(f"/v1/manyhands/studies/{sid}/join", json=body, headers=auth(u)).status_code == 201
    assert client.post(f"/v1/manyhands/studies/{sid}/join", json=body, headers=auth(u)).status_code == 409
    agent = make_user("Bot", is_agent=True)
    assert client.post(f"/v1/manyhands/studies/{sid}/join", json=body, headers=auth(agent)).status_code == 403


def test_full_flow_blinding_release_credit(client, world, db):
    prop, labs = world
    sid, v = frozen(client, prop)
    for u, g in labs:
        r = client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Sig"},
                        headers=auth(u))
        assert r.status_code == 201
    # invalid data rejected, wrong version rejected, deviations required
    u0, _ = labs[0]
    bad = {"data": [{"temp_c": 500, "arm": "a"}], "protocol_version": 1, "deviations": []}
    assert client.post(f"/v1/manyhands/studies/{sid}/submissions", json=bad, headers=auth(u0)).status_code == 400
    nodev = {"data": [{"temp_c": 50, "arm": "a"}], "protocol_version": 1}
    assert client.post(f"/v1/manyhands/studies/{sid}/submissions", json=nodev, headers=auth(u0)).status_code == 422
    for i, (u, _) in enumerate(labs[:2]):
        good = {"data": [{"temp_c": 90 + i, "arm": "a"}], "protocol_version": 1, "deviations": ["used 9 ml"] if i else []}
        r = client.post(f"/v1/manyhands/studies/{sid}/submissions", json=good, headers=auth(u))
        assert r.status_code == 201 and r.json()["seal_id"]
        # sealed: cannot replace
        assert client.post(f"/v1/manyhands/studies/{sid}/submissions", json=good, headers=auth(u)).status_code == 409
    # blinded: lab 2 and the proposer cannot see results or others' data
    assert client.get(f"/v1/manyhands/studies/{sid}/results", headers=auth(prop)).status_code == 403
    assert client.get(f"/v1/manyhands/studies/{sid}/results", headers=auth(labs[2][0])).status_code == 403
    assert client.post(f"/v1/manyhands/studies/{sid}/release", headers=auth(prop)).status_code == 409
    # third lab drops out -> all remaining are in
    assert client.post(f"/v1/manyhands/studies/{sid}/dropout", json={}, headers=auth(labs[2][0])).status_code == 200
    prog = client.get(f"/v1/manyhands/studies/{sid}/progress", headers=auth(prop)).json()
    assert prog["release_ready"] and prog["dropped"] == 1
    # participants only
    assert client.get(f"/v1/manyhands/studies/{sid}/results", headers=auth(labs[0][0])).status_code == 200  # lazy release
    res = client.get(f"/v1/manyhands/studies/{sid}/results", headers=auth(prop)).json()["pooled"]
    assert res["labs"] == 2 and res["rows"] == 2 and res["fields"]["temp_c"]["mean"] == 90.5
    assert [x["lab"] for x in res["authors"] if x["role"] == "lab"] == ["Lab B", "Lab C"]
    assert res["deviations"]
    # ledger credit logged per lab group
    from agora.modules.ledger import api as ledger
    assert ledger.contributions_for(db, "project", sid)
    # after release no more data
    assert client.post(f"/v1/manyhands/studies/{sid}/submissions", json=good, headers=auth(labs[2][0])).status_code in (404, 409)


def test_authors_order_rule(client, world, db):
    prop, labs = world
    sid, v = frozen(client, prop, authorship_rule="alphabetical_by_lab")
    for u, g in labs:
        client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Sig"}, headers=auth(u))
        client.post(f"/v1/manyhands/studies/{sid}/submissions",
                    json={"data": [{"temp_c": 1, "arm": "b"}], "protocol_version": 1, "deviations": []}, headers=auth(u))
    assert client.post(f"/v1/manyhands/studies/{sid}/release", headers=auth(prop)).status_code == 200
    pooled = client.get(f"/v1/manyhands/studies/{sid}/results", headers=auth(prop)).json()["pooled"]
    assert [a["lab"] for a in pooled["authors"] if a["role"] == "lab"] == ["Lab A", "Lab B", "Lab C"]


def test_late_submission_flagged_and_deadline_release(client, world, db):
    prop, labs = world
    sid, v = frozen(client, prop)
    u, g = labs[0]
    client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Sig"}, headers=auth(u))
    s = db.get(MHStudy, sid)
    s.deadline = utcnow() - timedelta(hours=1)
    db.commit()
    r = client.post(f"/v1/manyhands/studies/{sid}/submissions",
                    json={"data": [{"temp_c": 1, "arm": "b"}], "protocol_version": 1, "deviations": []}, headers=auth(u))
    assert r.json()["late"] is True
    assert mh_api.release_due(db) == 1


def test_recruit_uses_matching_and_notifies(client, world, db, monkeypatch):
    prop, labs = world
    sid, _ = frozen(client, prop)
    from agora.modules.matching import api as matching
    monkeypatch.setattr(matching, "search_people", lambda db, text, exclude_user_ids=(), limit=20:
                        [{"user_id": labs[0][0].id, "score": 0.9, "why": "method"}])
    r = client.post(f"/v1/manyhands/studies/{sid}/recruit", json={}, headers=auth(prop))
    assert r.json()["invited"][0]["user_id"] == labs[0][0].id
    assert client.get("/v1/manyhands/mine", headers=auth(labs[0][0])).json()["invites"]
    assert client.post(f"/v1/manyhands/studies/{sid}/recruit", json={}, headers=auth(labs[1][0])).status_code == 404


def test_export_and_delete(client, world, db, make_user):
    prop, labs = world
    sid, v = frozen(client, prop)
    u, g = labs[0]
    client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Real Name"}, headers=auth(u))
    assert mh_api.export_user_data(db, u.id)["labs"][0]["signed_name"] == "Real Name"
    from agora.core import events
    events.publish(db, "user.deleted", {"user_id": u.id})
    assert mh_api.export_user_data(db, u.id)["labs"] == []
    events.publish(db, "user.deleted", {"user_id": prop.id})
    assert db.get(MHStudy, sid).status == "cancelled"


def test_release_hands_off_a_manuscript_draft_to_publishing(client, world, db, make_user):
    prop, labs = world
    home = groups.create_group(db, "Prop lab", prop.id, [labs[0][0].id])  # Rep0 is also in the proposer's group
    db.commit()
    sid, v = frozen(client, prop, authorship_rule="proposer_first_then_alphabetical", group_id=home.id)
    for u, g in labs:
        client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Sig"}, headers=auth(u))
        client.post(f"/v1/manyhands/studies/{sid}/submissions",
                    json={"data": [{"temp_c": 1, "arm": "b"}], "protocol_version": 1, "deviations": []}, headers=auth(u))
    assert client.post(f"/v1/manyhands/studies/{sid}/release", headers=auth(prop)).status_code == 200
    db.expire_all()
    mid = db.get(MHStudy, sid).manuscript_id
    assert mid
    from agora.modules.publishing import api as pub
    from agora.modules.publishing.common import authors_of
    from agora.modules.publishing.manuscripts import latest_version

    st = pub.manuscript_status(db, mid)
    assert st["group_id"] == home.id and st["status"] == "draft" and st["title"] == "Does X boil at Y"
    assert [a.user_id for a in authors_of(db, mid)] == [prop.id, labs[0][0].id]  # members now, in the proposed order
    draft = latest_version(db, mid).content
    assert "Rep1 (Lab B) (not yet in this group)" in draft and "Rep2 (Lab A)" in draft


def test_release_without_proposer_group_makes_no_draft(client, world, db):
    prop, labs = world
    sid, v = frozen(client, prop)
    u, g = labs[0]
    client.post(f"/v1/manyhands/studies/{sid}/join", json={"group_id": g.id, "terms_hash": v["terms_hash"], "signed_name": "Sig"}, headers=auth(u))
    client.post(f"/v1/manyhands/studies/{sid}/submissions",
                json={"data": [{"temp_c": 1, "arm": "b"}], "protocol_version": 1, "deviations": []}, headers=auth(u))
    client.post(f"/v1/manyhands/studies/{sid}/release", headers=auth(prop))
    db.expire_all()
    assert db.get(MHStudy, sid).status == "released" and db.get(MHStudy, sid).manuscript_id is None
