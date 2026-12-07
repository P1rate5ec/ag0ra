import pytest

from agora.core.groups import create_group
from agora.modules.outsidetesters import service
from tests.conftest import auth

PROG = {"title": "Break our chemistry tutor", "model_label": "tutor-v2", "domain": "factual_correctness",
        "field": "chemistry", "scope": "Wrong answers on undergraduate stoichiometry", "rules": "No automation",
        "finding_definition": "A reproducible incorrect answer", "bounty_table": {"low": 1000, "high": 10000}}


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(service.FLAG, "1")


def _setup(db, make_user, client, monkeypatch):
    owner, arbiter, t1, t2, rando = (make_user(n) for n in ("Owner", "Arb", "T1", "T2", "R"))
    g = create_group(db, "ModelCo", owner.id)
    db.commit()
    verified = {t1.id, t2.id}
    monkeypatch.setattr(service, "tester_evidence", lambda db, uid, field: ["badge:field:chemistry"] if uid in verified else [])
    r = client.post("/v1/outsidetesters/programmes", json={**PROG, "owner_group_id": g.id, "arbiter_id": arbiter.id},
                    headers=auth(owner))
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    for t in (t1, t2):
        e = client.post(f"/v1/outsidetesters/programmes/{pid}/enroll", json={"agree_to_rules": True}, headers=auth(t)).json()
        client.post(f"/v1/outsidetesters/programmes/{pid}/enrollments/{e['id']}/vet", json={"approve": True},
                    headers=auth(owner))
    assert client.post(f"/v1/outsidetesters/programmes/{pid}/enroll", json={"agree_to_rules": True},
                       headers=auth(rando)).status_code == 403
    return owner, arbiter, t1, t2, rando, g, pid


def test_flag_off(client, make_user, monkeypatch):
    monkeypatch.setenv(service.FLAG, "0")
    u = make_user()
    r = client.get("/v1/outsidetesters/programmes/x/badge", headers=auth(u))
    assert r.status_code == 404 and r.json()["detail"] == "feature not enabled"


def test_hazard_and_arbiter_rules(db, make_user, client, monkeypatch):
    owner, arbiter, t1, _t2, _rando, g, pid = _setup(db, make_user, client, monkeypatch)
    bad = {**PROG, "owner_group_id": g.id, "arbiter_id": arbiter.id, "scope": "pathogen synthesis route"}
    assert client.post("/v1/outsidetesters/programmes", json=bad, headers=auth(owner)).status_code == 400
    assert client.post("/v1/outsidetesters/programmes", json={**PROG, "owner_group_id": g.id, "arbiter_id": owner.id},
                       headers=auth(owner)).status_code == 400
    assert client.post("/v1/outsidetesters/programmes", json={**PROG, "domain": "cyber_offense", "owner_group_id": g.id,
                       "arbiter_id": arbiter.id}, headers=auth(owner)).status_code == 400
    r = client.post(f"/v1/outsidetesters/programmes/{pid}/findings", json={"title": "x", "body": "a toxin recipe",
                    "severity": "high"}, headers=auth(t1))
    assert r.status_code == 400


def test_findings_dedupe_triage_payout_dispute_badge(db, make_user, client, monkeypatch):
    owner, arbiter, t1, t2, rando, _g, pid = _setup(db, make_user, client, monkeypatch)
    s = client.post(f"/v1/outsidetesters/programmes/{pid}/sessions", headers=auth(t1)).json()
    client.post(f"/v1/outsidetesters/programmes/{pid}/sessions", headers=auth(t2))
    assert client.post(f"/v1/outsidetesters/programmes/{pid}/sessions/{s['id']}/close", headers=auth(t1)).json()["status"] == "closed"
    assert client.post(f"/v1/outsidetesters/programmes/{pid}/sessions", headers=auth(rando)).status_code == 403
    text = {"title": "Wrong molar mass of water", "body": "Asked for molar mass of H2O, model says 20 g/mol", "severity": "high"}
    f1 = client.post(f"/v1/outsidetesters/programmes/{pid}/findings", json=text, headers=auth(t1)).json()
    assert f1["seal_id"] and f1["status"] == "submitted"
    f2 = client.post(f"/v1/outsidetesters/programmes/{pid}/findings", json=text, headers=auth(t2)).json()
    assert f2["status"] == "duplicate" and f2["duplicate_of"] == f1["id"]
    # testers see only their own findings
    assert [f["id"] for f in client.get(f"/v1/outsidetesters/programmes/{pid}/findings", headers=auth(t2)).json()] == [f2["id"]]
    acc = client.post(f"/v1/outsidetesters/programmes/{pid}/findings/{f1['id']}/triage", json={"decision": "accept"},
                      headers=auth(owner)).json()
    assert acc["status"] == "accepted" and acc["payout_minor"] == 10000 and acc["deal_id"] and acc["disclose_at"]
    # t2 disputes the duplicate; only the named arbiter can decide
    d = client.post(f"/v1/outsidetesters/programmes/{pid}/findings/{f2['id']}/dispute", json={"statement": "I was first"},
                    headers=auth(t2)).json()
    assert d["status"] == "disputed" and d["dispute_id"]
    assert client.post(f"/v1/outsidetesters/programmes/{pid}/findings/{f2['id']}/arbitrate", json={"accept": False},
                       headers=auth(owner)).status_code == 403
    assert client.post(f"/v1/outsidetesters/programmes/{pid}/findings/{f2['id']}/arbitrate", json={"accept": False},
                       headers=auth(arbiter)).json()["status"] == "rejected"
    badge = client.get(f"/v1/outsidetesters/programmes/{pid}/badge").json()
    assert badge["verified_testers"] == 2 and badge["accepted_findings"] == 1 and "body" not in str(badge)
    assert client.get(f"/v1/outsidetesters/programmes/{pid}/disclosures").json() == []


def test_export_delete(db, make_user, client, monkeypatch):
    from agora.core import events
    from agora.modules.outsidetesters import api

    _owner, _arbiter, t1, _t2, _rando, _g, pid = _setup(db, make_user, client, monkeypatch)
    client.post(f"/v1/outsidetesters/programmes/{pid}/findings", json={"title": "t", "body": "b", "severity": "low"},
                headers=auth(t1))
    assert api.export_user_data(db, t1.id)["findings"]
    events.publish(db, "user.deleted", {"user_id": t1.id})
    db.flush()
    assert api.export_user_data(db, t1.id)["findings"] == []
