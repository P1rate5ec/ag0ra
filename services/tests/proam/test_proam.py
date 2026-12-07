from datetime import timedelta

import pytest

from agora.core import events, groups
from agora.core.ids import utcnow
from agora.modules.proam import api as pa_api
from agora.modules.proam.models import PARequest
from tests.conftest import auth

FMT = {"fields": {"magnitude": {"type": "number", "min": 0, "max": 20}, "region": {"type": "string"}}}


@pytest.fixture
def world(make_user):
    return make_user("Sci"), make_user("Hob"), make_user("Hob2")


def profile(client, u, region="CA-ON", kinds=("telescope",), skills=("photometry",)):
    r = client.put("/v1/proam/profile", json={"skills": list(skills), "equipment": [{"kind": k} for k in kinds], "region": region}, headers=auth(u))
    assert r.status_code == 200, r.text
    return r.json()


def req(client, u, **kw):
    body = {"title": "Variable star campaign", "kind": "observation", "specs": "Measure V magnitude nightly for two weeks.",
            "data_format": FMT, "required_equipment": ["telescope"], "deadline": (utcnow() + timedelta(days=10)).isoformat(), **kw}
    return client.post("/v1/proam/requests", json=body, headers=auth(u))


def test_profile_rejects_precise_location(client, world):
    _, hob, _ = world
    for bad in ("45.4215, -75.6972", "12 Main Street 4"):
        r = client.put("/v1/proam/profile", json={"region": bad}, headers=auth(hob))
        assert r.status_code == 400
    assert client.put("/v1/proam/profile", json={"equipment": [{"kind": "laser cannon"}]}, headers=auth(hob)).status_code == 400
    assert profile(client, hob)["region"] == "CA-ON"


def test_hazard_requests_go_to_moderators(client, world, make_user):
    sci, hob, _ = world
    r = req(client, sci, specs="Collect water samples and test for toxic pathogens at the site.")
    assert r.status_code == 201 and r.json()["status"] == "pending_review" and "hazards" in r.json()["review_reasons"]
    rid = r.json()["id"]
    r2 = req(client, sci, title="Owl nest survey", specs="Count birds at each location during the season.", declared_protected_species=True)
    assert r2.json()["status"] == "pending_review"
    assert req(client, sci, specs="Interview participants about sleep, human subjects.").json()["status"] == "pending_review"
    profile(client, hob)
    assert client.get(f"/v1/proam/requests/{rid}", headers=auth(hob)).status_code == 404  # hidden until approved
    assert client.get("/v1/proam/requests", headers=auth(hob)).json() == []
    assert client.get("/v1/proam/review-queue", headers=auth(sci)).status_code == 403
    mod = make_user("Mod")
    q = client.get("/v1/proam/review-queue", headers=auth(mod, "moderator")).json()
    assert len(q) == 3
    assert client.post(f"/v1/proam/review-queue/{rid}", json={"accept": False, "note": "no"}, headers=auth(mod, "moderator")).json()["status"] == "blocked"
    assert client.post("/v1/proam/claim", json={}, headers=auth(hob)).status_code in (404, 405)


def test_request_validation(client, world, db):
    sci, _, _ = world
    assert req(client, sci, credit_type="paid").status_code == 400
    assert req(client, sci, credit_type="co_authorship").status_code == 400
    assert req(client, sci, kind="teleport").status_code == 400
    assert req(client, sci, data_format={}).status_code == 400
    assert req(client, sci, required_equipment=["flux capacitor"]).status_code == 400
    g = groups.create_group(db, "G", sci.id)
    db.commit()
    assert req(client, sci, credit_type="co_authorship", credit_group_id=g.id).status_code == 201


def test_matching_by_equipment_region(client, world):
    sci, hob, hob2 = world
    profile(client, hob, "CA-ON", ["telescope"])
    profile(client, hob2, "US-CA", ["microscope"])
    rid = req(client, sci, region="CA-ON").json()["id"]
    m = client.get(f"/v1/proam/requests/{rid}/matches", headers=auth(sci)).json()
    assert [x["user_id"] for x in m] == [hob.id]
    assert client.get(f"/v1/proam/requests/{rid}/matches", headers=auth(hob)).status_code == 404
    lst = client.get("/v1/proam/requests", headers=auth(hob)).json()
    assert lst[0]["match_score"] > 0
    assert client.get("/v1/proam/requests", headers=auth(hob2)).json()[0]["match_score"] == 0.0


def test_full_flow_ledger_credit_and_tier(client, world, db):
    sci, hob, _ = world
    g = groups.create_group(db, "SciLab", sci.id, [hob.id])  # hobbyist is a member so ledger can log
    db.commit()
    profile(client, hob)
    rid = req(client, sci, credit_type="co_authorship", credit_group_id=g.id).json()["id"]
    assert client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(sci)).status_code == 400
    cid = client.post(f"/v1/proam/requests/{rid}/claim", json={"note": "I have a 8in dob"}, headers=auth(hob)).json()["claim_id"]
    sub = {"metadata": {"magnitude": 9.5, "region": "CA-ON"}, "notes": "clear skies"}
    assert client.post(f"/v1/proam/claims/{cid}/submissions", json=sub, headers=auth(hob)).status_code == 409  # not assigned yet
    assert client.post(f"/v1/proam/claims/{cid}/decide", json={"accept": True}, headers=auth(hob)).status_code == 404
    assert client.post(f"/v1/proam/claims/{cid}/decide", json={"accept": True}, headers=auth(sci)).json()["status"] == "assigned"
    bad = {"metadata": {"magnitude": 99, "region": "CA-ON"}}
    assert client.post(f"/v1/proam/claims/{cid}/submissions", json=bad, headers=auth(hob)).status_code == 400
    gps = {"metadata": {"magnitude": 9, "region": "CA-ON", "gps": "45.1,-75.2"}}
    assert client.post(f"/v1/proam/claims/{cid}/submissions", json=gps, headers=auth(hob)).status_code == 400
    precise = {"metadata": {"magnitude": 9, "region": "45.4215, -75.6972"}}
    assert client.post(f"/v1/proam/claims/{cid}/submissions", json=precise, headers=auth(hob)).status_code == 400
    assert client.post(f"/v1/proam/claims/{cid}/submissions", json=sub, headers=auth(sci)).status_code == 404
    sid = client.post(f"/v1/proam/claims/{cid}/submissions", json=sub, headers=auth(hob)).json()["submission_id"]
    assert client.post(f"/v1/proam/submissions/{sid}/decide", json={"accept": True}, headers=auth(hob)).status_code == 404
    r = client.post(f"/v1/proam/submissions/{sid}/decide", json={"accept": True}, headers=auth(sci)).json()
    assert r["hobbyist_tier"] == "contributor"
    from agora.modules.ledger import api as ledger
    assert any(e["user_id"] == hob.id for e in ledger.contributions_for(db, "project", rid))
    rec = client.get(f"/v1/proam/profiles/{hob.id}", headers=auth(sci)).json()
    assert rec["accepted_count"] == 1 and rec["record"][0]["credit_type"] == "co_authorship"
    assert pa_api.hobbyist_tier(db, hob.id) == "contributor"


def test_paid_creates_sandbox_escrow_deal(client, world):
    sci, hob, _ = world
    profile(client, hob)
    rid = req(client, sci, credit_type="paid", pay_amount_minor=2500).json()["id"]
    cid = client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(hob)).json()["claim_id"]
    r = client.post(f"/v1/proam/claims/{cid}/decide", json={"accept": True}, headers=auth(sci)).json()
    assert r["escrow_deal_id"]


def test_assists_credit_and_reject(client, world, db, monkeypatch):
    sci, hob, _ = world
    profile(client, hob)
    rid = req(client, sci, credit_type="assists").json()["id"]
    cid = client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(hob)).json()["claim_id"]
    client.post(f"/v1/proam/claims/{cid}/decide", json={"accept": True}, headers=auth(sci))
    sub = {"metadata": {"magnitude": 9.5, "region": "CA-ON"}}
    sid = client.post(f"/v1/proam/claims/{cid}/submissions", json=sub, headers=auth(hob)).json()["submission_id"]
    assert client.post(f"/v1/proam/submissions/{sid}/decide", json={"accept": False, "note": "blurry"}, headers=auth(sci)).json()["hobbyist_tier"] == "newcomer"
    sid = client.post(f"/v1/proam/claims/{cid}/submissions", json=sub, headers=auth(hob)).json()["submission_id"]
    called = {}
    from agora.modules.assists import api as assists
    monkeypatch.setattr(assists, "give", lambda db, g, r, text, kind=None, cid=None, link=None: called.update(g=g, r=r) or {})
    client.post(f"/v1/proam/submissions/{sid}/decide", json={"accept": True}, headers=auth(sci))
    assert called == {"g": sci.id, "r": hob.id}


def test_claim_limits_blocks_agents(client, world, make_user, db):
    sci, hob, hob2 = world
    bot = make_user("Bot", is_agent=True)
    profile(client, hob)
    profile(client, hob2)
    rid = req(client, sci, max_takers=1).json()["id"]
    assert client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(bot)).status_code == 403
    assert client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(hob)).status_code == 201
    assert client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(hob)).status_code == 409
    assert client.post(f"/v1/proam/requests/{rid}/claim", json={}, headers=auth(hob2)).status_code == 409


def test_export_delete(client, world, db):
    sci, hob, _ = world
    profile(client, hob)
    rid = req(client, sci).json()["id"]
    assert pa_api.export_user_data(db, hob.id)["profile"]["region"] == "CA-ON"
    events.publish(db, "user.deleted", {"user_id": hob.id})
    assert pa_api.export_user_data(db, hob.id)["profile"] is None
    events.publish(db, "user.deleted", {"user_id": sci.id})
    assert db.get(PARequest, rid).status == "closed"
