from agora.core.groups import create_group
from agora.modules.score import scorer
from tests.conftest import auth

H = "a" * 64
SCHEMA = {"fields": [{"name": "accuracy", "min": 0, "max": 1, "decimals": 2}]}


def _setup(db, make_user, client, **extra):
    ma, da, outsider = make_user("ModelAdmin"), make_user("DataAdmin"), make_user("Out")
    gm, gd = create_group(db, "ModelCo", ma.id), create_group(db, "DataLab", da.id)
    db.commit()
    r = client.post("/v1/score/proposals", json={"model_group_id": gm.id, "data_group_id": gd.id, "title": "Eval",
                                                 "metrics": ["accuracy"], "sheet_schema": SCHEMA, **extra},
                    headers=auth(ma))
    assert r.status_code == 200, r.text
    return ma, da, outsider, gm, gd, r.json()["id"]


def _open_and_score(client, ma, da, gm, gd, pid, value=0.8765):
    assert client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(ma)).json()["status"] == "proposed"
    r = client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(da))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open" and r.json()["session_id"]
    for u, g in ((ma, gm), (da, gd)):
        assert client.post(f"/v1/score/proposals/{pid}/manifest", json={"group_id": g.id, "items": [{"name": "x", "sha256": H}]},
                           headers=auth(u)).status_code == 200
    scorer.set_scorer(scorer.FakeScorer({"accuracy": value}))
    try:
        return client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
    finally:
        scorer.set_scorer(None)


def test_full_flow_release_and_wipe(db, make_user, client):
    ma, da, outsider, gm, gd, pid = _setup(db, make_user, client, visibility="public")
    assert client.get(f"/v1/score/proposals/{pid}", headers=auth(outsider)).status_code == 404
    r = _open_and_score(client, ma, da, gm, gd, pid)
    assert r.json()["status"] == "scored" and r.json()["sheet"] == {"accuracy": 0.88}
    assert client.get(f"/v1/score/public/{pid}").status_code == 404
    assert client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(ma)).json()["status"] == "scored"
    r = client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(da)).json()
    assert r["status"] == "wiped" and r["released"] and r["sheet"] == {"accuracy": 0.88}
    from agora.modules.neutralground import api as ng

    assert ng.session_status(db, r["session_id"])["status"] == "wiped"
    assert client.get(f"/v1/score/public/{pid}").json()["sheet"] == {"accuracy": 0.88}


def test_bad_sheet_rejected_and_agents_blocked(db, make_user, client):
    ma, da, _outsider, gm, gd, pid = _setup(db, make_user, client)
    r = _open_and_score(client, ma, da, gm, gd, pid, value=5.0)
    assert r.status_code == 409
    bot = make_user("Bot", is_agent=True)
    assert client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(bot)).status_code == 403


def test_run_cap_per_pair(db, make_user, client, monkeypatch):
    monkeypatch.setenv("AGORA_SCORE_MAX_RUNS_PER_PAIR", "1")
    ma, da, _outsider, gm, gd, pid = _setup(db, make_user, client)
    assert _open_and_score(client, ma, da, gm, gd, pid).status_code == 200
    r = client.post("/v1/score/proposals", json={"model_group_id": gm.id, "data_group_id": gd.id, "title": "Again",
                                                 "metrics": ["accuracy"], "sheet_schema": SCHEMA}, headers=auth(ma))
    pid2 = r.json()["id"]
    client.post(f"/v1/score/proposals/{pid2}/approve", headers=auth(ma))
    assert client.post(f"/v1/score/proposals/{pid2}/approve", headers=auth(da)).status_code == 409


def test_payment_deal_and_export(db, make_user, client):
    from agora.modules.score import api

    ma, da, _outsider, _gm, _gd, pid = _setup(db, make_user, client, price_minor=5000)
    client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(ma))
    r = client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(da)).json()
    assert r["price_minor"] == 5000 and r["deal_id"]
    assert api.export_user_data(db, ma.id)["proposed"]
