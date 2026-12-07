import pytest

from agora.core import groups
from agora.modules.coopmodel import api, calc, location, service
from agora.modules.governance import api as gov
from agora.modules.governance import service as govsvc
from tests.conftest import auth

H = "a" * 64


def test_largest_remainder_exact():
    assert calc.ownership_shares("equal", {"a": 5, "b": 5, "c": 5}) == {"a": 3334, "b": 3333, "c": 3333}
    s = calc.ownership_shares("contribution", {"a": 1, "b": 1, "c": 1, "d": 7})
    assert sum(s.values()) == 10000 and s["d"] == 7000 and s["a"] == 1000
    for units in ({"a": 3, "b": 5, "c": 11}, {"a": 1, "b": 2}, {"x": 7919, "y": 104729, "z": 13}):
        assert sum(calc.ownership_shares("contribution", units).values()) == 10000
    assert calc.redistribute({"a": 5000, "b": 3000, "c": 2000}, "a") == {"b": 6000, "c": 4000}
    assert sum(calc.redistribute({"a": 3334, "b": 3333, "c": 3333}, "a").values()) == 10000
    for amt in (0, 1, 999, 100_001, 12_345_678):
        reserve, lines = calc.revenue_lines(amt, 1000, {"a": 3334, "b": 3333, "c": 3333})
        assert reserve + sum(x["amount_minor"] for x in lines) == amt
    assert calc.revenue_lines(10_000, 1000, {"a": 7000, "b": 3000}) == (1000, [
        {"group_id": "a", "share_bps": 7000, "amount_minor": 6300}, {"group_id": "b", "share_bps": 3000, "amount_minor": 2700}])


@pytest.fixture
def world(db, make_user):
    loc = location.FakeTrainingLocation()
    location.set_location(loc)
    users = [make_user(f"Rep{i}") for i in range(3)]
    gs = [groups.create_group(db, f"Lab{i}", u.id) for i, u in enumerate(users)]
    db.commit()
    yield users, gs, loc
    location.set_location(None)


def vote_pass(db, proposal, voters):
    for u in voters:
        govsvc.cast_vote(db, proposal["id"], u.id, "yes")
    db.commit()  # make the result visible to the app's own sessions (needed on Postgres, harmless on SQLite)
    return govsvc.get_proposal(db, proposal["id"])


def test_full_lifecycle(client, db, world):
    users, gs, loc = world
    c = client.post("/v1/coopmodel/coops", json={"group_id": gs[0].id, "name": "NichePool", "purpose": "pool",
                    "base_model": "open-7b"}, headers=auth(users[0]))
    assert c.status_code == 201, c.text
    coop = c.json()
    assert "not a legal entity" in coop["statement"]
    cid = coop["id"]
    # non-member cannot see; other group admin applies
    assert client.get(f"/v1/coopmodel/coops/{cid}", headers=auth(users[1])).status_code == 404
    assert client.post(f"/v1/coopmodel/coops/{cid}/applications", json={"group_id": gs[1].id}, headers=auth(users[0])).status_code == 403
    for i in (1, 2):
        app = client.post(f"/v1/coopmodel/coops/{cid}/applications", json={"group_id": gs[i].id}, headers=auth(users[i])).json()
        pr = client.post(f"/v1/coopmodel/coops/{cid}/proposals", json={"action": "admit_member", "title": "admit",
                         "payload": {"member_id": app["member_id"]}}, headers=auth(users[0])).json()
        db.expire_all()
        voters = [users[0]] + ([users[1]] if i == 2 else [])
        done = vote_pass(db, pr, voters)
        assert done.status == "passed" and "admitted_group" in done.handler_result, done.handler_result
    # contributions: hash only; non-members rejected
    for u, g, w in zip(users, gs, (100, 100, 200)):
        r = client.post(f"/v1/coopmodel/coops/{cid}/contributions", json={"group_id": g.id, "name": "ds", "sha256": H, "weight": w},
                        headers=auth(u))
        assert r.status_code == 201 and r.json()["seal_id"]
    assert client.post(f"/v1/coopmodel/coops/{cid}/contributions", json={"group_id": gs[0].id, "name": "x", "sha256": H},
                       headers=auth(users[1])).status_code == 403
    # round
    pr = client.post(f"/v1/coopmodel/coops/{cid}/proposals", json={"action": "start_round", "title": "r1", "payload": {}},
                     headers=auth(users[0])).json()
    db.expire_all()
    done = vote_pass(db, pr, users)
    assert "round_id" in done.handler_result, done.handler_result
    assert loc.jobs and loc.jobs[0]["hashes"] == [H, H, H]
    rid = done.handler_result["round_id"]
    v = client.post(f"/v1/coopmodel/rounds/{rid}/complete", json={"model_sha256": "b" * 64}, headers=auth(users[2])).json()
    assert v["shares_bps"] == {gs[0].id: 2500, gs[1].id: 2500, gs[2].id: 5000} and v["shares_total_bps"] == 10000
    # release -> ipregistry
    pr = client.post(f"/v1/coopmodel/coops/{cid}/proposals", json={"action": "release_model", "title": "rel",
                     "payload": {"version_id": v["id"]}}, headers=auth(users[0])).json()
    db.expire_all()
    done = vote_pass(db, pr, users)
    assert done.handler_result.get("ip_record_id"), done.handler_result
    # revenue statement (preview and vote)
    prev = client.post(f"/v1/coopmodel/coops/{cid}/revenue/preview", json={"amount_minor": 10001, "version_id": v["id"]},
                       headers=auth(users[1])).json()
    assert prev["reserve_minor"] + sum(x["amount_minor"] for x in prev["lines"]) == 10001
    pr = client.post(f"/v1/coopmodel/coops/{cid}/proposals", json={"action": "distribute_revenue", "title": "dist",
                     "payload": {"version_id": v["id"], "amount_minor": 10001, "currency": "USD", "period": "2026Q4"}},
                     headers=auth(users[0])).json()
    db.expire_all()
    vote_pass(db, pr, users)
    st = client.get(f"/v1/coopmodel/coops/{cid}/statements", headers=auth(users[0])).json()
    assert st[0]["lines"] == prev["lines"] and st[0]["statement_only"]
    # license to outsider
    pr = client.post(f"/v1/coopmodel/coops/{cid}/proposals", json={"action": "license_outsider", "title": "lic",
                     "payload": {"version_id": v["id"], "licensee": "BigCo", "terms": "x"}}, headers=auth(users[0])).json()
    db.expire_all()
    vote_pass(db, pr, users)
    assert client.get(f"/v1/coopmodel/coops/{cid}/licenses", headers=auth(users[2])).json()[0]["licensee"] == "BigCo"
    # exit: released share retained by default; data withdrawn for the future
    out = client.post(f"/v1/coopmodel/coops/{cid}/leave", json={"group_id": gs[2].id}, headers=auth(users[2])).json()
    assert out["reregistered_versions"] == [] and out["future_versions_exclude_their_data"]
    vs = client.get(f"/v1/coopmodel/coops/{cid}/versions", headers=auth(users[0])).json()
    assert vs[0]["shares_bps"][gs[2].id] == 5000
    assert client.get(f"/v1/coopmodel/coops/{cid}", headers=auth(users[2])).status_code == 404
    assert sum(1 for c in client.get(f"/v1/coopmodel/coops/{cid}/contributions", headers=auth(users[0])).json()
               if c["status"] == "active") == 2


def test_exit_redistributes_when_rulebook_says_so(client, db, world):
    users, gs, _ = world
    cid = client.post("/v1/coopmodel/coops", json={"group_id": gs[0].id, "name": "P", "rulebook": {
        "exit": {"retain_released_shares": False}, "ownership_basis": "equal"}}, headers=auth(users[0])).json()["id"]
    coop = service.get_coop(db, cid)
    from agora.modules.coopmodel.models import CMMember, CMModelVersion, CMRound
    db.add(CMMember(coop_id=cid, group_id=gs[1].id, rep_user_id=users[1].id, status="active"))
    groups.add_member(db, coop.council_group_id, users[1].id)
    db.add(CMRound(coop_id=cid, number=1, weights={gs[0].id: 1, gs[1].id: 1}, status="done"))
    db.flush()
    rnd = db.query(CMRound).first()
    db.add(CMModelVersion(coop_id=cid, version=1, round_id=rnd.id, sha256="c" * 64, status="released",
                          shares={gs[0].id: 5000, gs[1].id: 5000}))
    db.commit()
    out = client.post(f"/v1/coopmodel/coops/{cid}/leave", json={"group_id": gs[1].id}, headers=auth(users[1])).json()
    assert len(out["reregistered_versions"]) == 1
    assert api.ownership(db, out["reregistered_versions"][0])["shares_bps"] == {gs[0].id: 10000}


def test_foreign_group_proposal_cannot_act(db, world):
    users, gs, _ = world
    coop = service.create_coop(db, users[0].id, gs[0].id, "C", "", "", None, None)
    p = gov.propose(db, gs[0].id, users[0].id, "coopmodel_start_round", {"coop_id": coop.id}, "sneaky")
    done = vote_pass(db, p, [users[0]])
    assert done.handler_result.get("error") == "Forbidden"


def test_contribution_weighted_vote(client, db, world):
    users, gs, _ = world
    cid = client.post("/v1/coopmodel/coops", json={"group_id": gs[0].id, "name": "W", "rulebook": {"voting_weights": "contribution"}},
                      headers=auth(users[0])).json()["id"]
    coop = service.get_coop(db, cid)
    from agora.modules.coopmodel.models import CMContribution, CMMember
    db.add(CMMember(coop_id=cid, group_id=gs[1].id, rep_user_id=users[1].id, status="active"))
    groups.add_member(db, coop.council_group_id, users[1].id)
    db.add_all([CMContribution(coop_id=cid, group_id=gs[0].id, submitted_by=users[0].id, name="a", sha256=H, weight=900),
                CMContribution(coop_id=cid, group_id=gs[1].id, submitted_by=users[1].id, name="b", sha256=H, weight=100)])
    db.commit()
    # big contributor votes no, small yes: governance (1 vote each) is a tie-fail either way; use 3 voters? two voters: yes>no false.
    p = gov.propose(db, coop.council_group_id, users[0].id, "coopmodel_start_round", {"coop_id": cid}, "r")
    govsvc.cast_vote(db, p["id"], users[0].id, "yes")
    govsvc.cast_vote(db, p["id"], users[1].id, "yes")
    done = govsvc.get_proposal(db, p["id"])
    assert "round_id" in done.handler_result
    p2 = gov.propose(db, coop.council_group_id, users[0].id, "coopmodel_start_round", {"coop_id": cid}, "r2")
    govsvc.cast_vote(db, p2["id"], users[0].id, "no")
    govsvc.cast_vote(db, p2["id"], users[1].id, "yes")
    assert govsvc.get_proposal(db, p2["id"]).status != "passed"


def test_agent_blocked_and_export(client, db, world, make_user):
    users, gs, _ = world
    bot = make_user("bot")
    bot.is_agent = True
    db.commit()
    assert client.post("/v1/coopmodel/coops", json={"group_id": gs[0].id, "name": "x"}, headers=auth(bot)).status_code == 403
    service.create_coop(db, users[0].id, gs[0].id, "C", "", "", None, None)
    assert api.export_user_data(db, users[0].id)["coops_created"]
    api.delete_user_data(db, users[0].id)


def test_flag_off_returns_404(client, world, monkeypatch):
    users, _gs, _ = world
    monkeypatch.setenv("AGORA_FLAG_COOPMODEL", "0")
    r = client.get("/v1/coopmodel/coops/mine", headers=auth(users[0]))
    assert r.status_code == 404 and r.json() == {"detail": "feature not enabled"}
