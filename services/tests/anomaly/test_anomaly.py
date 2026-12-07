from datetime import timedelta

import pytest

from agora.core import events
from agora.core.groups import add_member
from agora.core.ids import utcnow
from agora.modules.anomaly import api, service
from agora.modules.anomaly.models import AnomalyEntry, AnomalyMatch
from tests.conftest import auth

BASE = {"system": "HEK293 cell line", "method": "western blot of phospho kinase", "conditions": "37C serum starved 24h",
        "expected": "band decreases after inhibitor", "observed": "band doubled in intensity after inhibitor treatment",
        "magnitude": "2x", "direction": "up", "free_text": "private note"}


def entry(client, user, **kw):
    return client.post("/v1/anomaly/entries", json={**BASE, **kw}, headers=auth(user))


@pytest.fixture
def notes(monkeypatch):
    sent = []
    monkeypatch.setattr(service, "notify", lambda db, uid, kind, title, body="", data=None: sent.append((uid, kind, title, body, data)))
    return sent


def test_private_and_complete(client, make_user):
    a, b = make_user(), make_user()
    r = entry(client, a)
    assert r.status_code == 201 and r.json()["seal_id"]
    eid = r.json()["id"]
    assert client.get(f"/v1/anomaly/entries/{eid}", headers=auth(b)).status_code == 404
    assert client.delete(f"/v1/anomaly/entries/{eid}", headers=auth(b)).status_code == 404
    assert client.get("/v1/anomaly/entries", headers=auth(b)).json() == []
    thin = client.post("/v1/anomaly/entries", json={"system": "x", "method": "y", "observed": "z"}, headers=auth(a))
    assert thin.status_code == 422


def test_group_visibility(client, db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    from agora.core.models import Group
    g = Group(name="lab", created_by=a.id)
    db.add(g)
    db.flush()
    add_member(db, g.id, a.id, "admin")
    add_member(db, g.id, b.id)
    db.commit()
    eid = entry(client, a, group_id=g.id).json()["id"]
    assert client.get(f"/v1/anomaly/entries/{eid}", headers=auth(b)).status_code == 200
    assert client.get(f"/v1/anomaly/entries/{eid}", headers=auth(c)).status_code == 404
    assert entry(client, c, group_id=g.id).status_code == 403


def test_match_notifies_without_content_and_mutual_consent(client, db, make_user, notes):
    a, b = make_user("Alice"), make_user("Bob")
    entry(client, a)
    assert notes == []
    r = entry(client, b, free_text="different")
    assert "match" not in r.text
    assert sorted(n[0] for n in notes) == sorted([a.id, b.id])
    for _, kind, title, body, data in notes:
        assert kind == "anomaly.match" and "similar anomaly" in title
        assert "HEK293" not in body and set(data) == {"match_id", "entry_id"}
    ma = client.get("/v1/anomaly/matches", headers=auth(a)).json()[0]
    assert set(ma) == {"match_id", "my_entry_id", "my_consent", "status", "message"}
    mid = ma["match_id"]
    out = client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(a)).json()
    assert out["status"] == "pending" and "introduction" not in out
    out = client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(b)).json()
    assert out["status"] == "introduced"
    assert "connect_request" not in out["introduction"] and "other_user_id" not in out["introduction"]
    c = make_user()
    assert client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(c)).status_code == 404


def test_decline_is_invisible_to_other(client, make_user, notes):
    a, b = make_user(), make_user()
    entry(client, a)
    entry(client, b)
    mid = client.get("/v1/anomaly/matches", headers=auth(a)).json()[0]["match_id"]
    client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": False}, headers=auth(a))
    mb = client.get("/v1/anomaly/matches", headers=auth(b)).json()[0]
    assert mb["status"] == "pending" and mb["my_consent"] is None
    assert client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(b)).json()["status"] == "pending"


def test_dissimilar_and_connected_not_matched(client, db, make_user, notes, monkeypatch):
    a, b, c = make_user(), make_user(), make_user()
    entry(client, a)
    entry(client, b, system="zebrafish embryo", method="light sheet microscopy imaging", conditions="28C dark cycle",
          expected="uniform fluorescence everywhere", observed="stripes of reduced signal appear periodically", magnitude="10%", direction="down")
    assert notes == []
    from agora.modules.requests import api as rq
    monkeypatch.setattr(rq, "are_connected", lambda db_, x, y: True)
    entry(client, c)
    assert notes == []


def test_independence_shared_group_and_coauthors(db, make_user, monkeypatch):
    from agora.core.models import Group
    a, b = make_user(), make_user()
    ea = AnomalyEntry(creator_id=a.id, sha256="0" * 64)
    eb = AnomalyEntry(creator_id=b.id, sha256="0" * 64)
    assert service.independent(db, ea, eb)
    from agora.modules.integrations import api as iapi
    monkeypatch.setattr(iapi, "coauthor_keys", lambda d, u: {"orcid:1"})
    assert not service.independent(db, ea, eb)
    monkeypatch.undo()
    g = Group(name="g", created_by=a.id)
    db.add(g)
    db.flush()
    add_member(db, g.id, a.id, "admin")
    add_member(db, g.id, b.id)
    assert not service.independent(db, ea, eb)


def test_cooldown_and_job(client, db, make_user, notes):
    a, b, c = make_user(), make_user(), make_user()
    entry(client, a)
    entry(client, b)
    assert len(notes) == 2
    entry(client, c)  # a and b are cooling down, so no match with c
    assert len(notes) == 2
    assert api.find_matches(db) == 0
    assert api.find_matches(db, utcnow() + timedelta(days=8)) >= 1


def test_hash_only_mode_and_rate_limit(client, db, make_user, notes):
    from agora.core import embeddings
    a, b = make_user(), make_user()
    entry(client, a)
    vec = embeddings.get_embedder().embed([service.normalise(BASE)])[0]
    h = {"mode": "hash_only", "vector": vec, "tags": ["kinase", "hek293", "western"], "sha256": "ab" * 32}
    bad = client.post("/v1/anomaly/entries", json={**h, "tags": ["x"]}, headers=auth(b))
    assert bad.status_code == 422
    r = client.post("/v1/anomaly/entries", json=h, headers=auth(b))
    assert r.status_code == 201 and r.json()["system"] is None and len(notes) == 2
    for _ in range(service.MAX_ENTRIES_PER_DAY):
        last = entry(client, a, system="zz" + str(_))
    assert last.status_code == 429


def test_delete_export_user_deleted(client, db, make_user, notes):
    a, b = make_user(), make_user()
    entry(client, a)
    entry(client, b)
    assert len(api.export_user_data(db, a.id)["entries"]) == 1
    events.publish(db, "user.deleted", {"user_id": a.id})
    db.flush()
    row = db.query(AnomalyEntry).filter_by(creator_id="deleted").one()
    assert row.observed is None and row.sha256 and row.vector is None
    assert db.query(AnomalyMatch).one().status == "closed"


def test_no_user_id_before_connect_data(client, db, make_user, notes):
    a, b = make_user("Alice"), make_user("Bob")
    seen = [entry(client, a).text, entry(client, b, free_text="x").text]
    mid = client.get("/v1/anomaly/matches", headers=auth(a)).json()[0]["match_id"]
    assert client.post(f"/v1/anomaly/matches/{mid}/connect-data", headers=auth(a)).status_code == 409
    seen.append(client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(a)).text)
    assert client.post(f"/v1/anomaly/matches/{mid}/connect-data", headers=auth(a)).status_code == 409
    seen.append(client.post(f"/v1/anomaly/matches/{mid}/consent", json={"consent": True}, headers=auth(b)).text)
    for u in (a, b):
        seen.append(client.get("/v1/anomaly/matches", headers=auth(u)).text)
    seen.append(str([n[1:] for n in notes]))  # recipient id is the routing key, not payload
    for t in seen:
        assert a.id not in t and b.id not in t
    intro = client.get("/v1/anomaly/matches", headers=auth(a)).json()[0]["introduction"]
    assert intro["handle"]
    assert client.post(f"/v1/anomaly/matches/{mid}/connect-data", headers=auth(make_user()), ).status_code in (404, 422)
    assert client.post(f"/v1/anomaly/matches/{mid}/connect-data", headers=auth(a)).json()["connect_request"]["to_user_id"] == b.id
    assert client.post(f"/v1/anomaly/matches/{mid}/connect-data", headers=auth(b)).json()["connect_request"]["to_user_id"] == a.id
