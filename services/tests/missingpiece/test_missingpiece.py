from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core.ids import utcnow
from agora.core.models import EventLog, Group
from agora.modules.missingpiece import api, opportunity, replicate, service
from agora.modules.missingpiece.models import MPPing
from tests.conftest import auth


@pytest.fixture
def world(db, make_user, monkeypatch):
    users = [make_user(f"P{i}") for i in range(10)]
    state = {"blocked": set(), "texts": []}

    def fake_search(db_, text, exclude, limit):
        state["texts"].append(text)
        return [{"user_id": u.id, "score": 1 - i / 100, "why": f"why {i}"} for i, u in enumerate(users)
                if u.id not in exclude][:limit]

    monkeypatch.setattr(service, "search_people", fake_search)
    monkeypatch.setattr(service, "blocked_ids", lambda d, uid: {b for a, b in state["blocked"] if a == uid} | {a for a, b in state["blocked"] if b == uid})
    monkeypatch.setattr(service, "is_blocked", lambda d, a, b: (a, b) in state["blocked"] or (b, a) in state["blocked"])
    monkeypatch.setattr(service, "check_text", lambda *t: None)
    return users, state


def pinged(db, rid):
    return {p.user_id for p in db.query(MPPing).filter_by(request_id=rid)}


def test_create_pings_top_n_excluding_author_blocked_optout(db, world):
    users, state = world
    author = users[0]
    state["blocked"].add((author.id, users[1].id))
    service.set_pings_enabled(db, users[2].id, False)
    req = service.create_request(db, author.id, "Need Bayesian stats", skills=["bayes"], offers=["coauthorship"])
    got = pinged(db, req.id)
    assert len(got) == 5
    assert author.id not in got and users[1].id not in got and users[2].id not in got
    assert req.visibility == "targeted"
    assert service.board(db, users[5].id) == []


def test_weekly_cap_and_widen(db, world):
    users, _ = world
    author = users[0]
    r1 = service.create_request(db, author.id, "one")
    first = pinged(db, r1.id)
    for t in ("two", "three"):
        service.create_request(db, author.id, t, batch_size=9)
    # a person pinged by 3 requests is capped
    cnt = service.pings_this_week(db, users[1].id)
    assert cnt <= service.WEEKLY_PING_CAP
    assert service.widen_due(db, utcnow()) == 0  # window not elapsed
    n = service.widen_due(db, utcnow() + timedelta(hours=100))
    assert n >= 1
    assert pinged(db, r1.id) > first or len(pinged(db, r1.id)) >= len(first)
    assert all(service.pings_this_week(db, u.id) <= service.WEEKLY_PING_CAP for u in users)


def test_respond_refer_connect_close(db, world):
    users, _ = world
    author = users[0]
    req = service.create_request(db, author.id, "Need help")
    helper = next(u for u in users if u.id in pinged(db, req.id))
    service.respond(db, req.id, helper.id, "help", "I know this")
    hs = service.helpers(db, req.id, author.id)
    assert hs[0]["user_id"] == helper.id and hs[0]["why"]
    data = service.connect_data(db, req.id, author.id, helper.id)
    assert data["to_user_id"] == helper.id
    outsider = users[9]
    assert outsider.id not in pinged(db, req.id)
    with pytest.raises(HTTPException):
        service.respond(db, req.id, outsider.id, "help")
    ref = service.refer(db, req.id, helper.id, outsider.id)
    assert ref.referred_by == helper.id
    with pytest.raises(HTTPException):
        service.refer(db, req.id, helper.id, outsider.id)
    with pytest.raises(HTTPException):
        service.close_request(db, req.id, helper.id)  # not owner
    with pytest.raises(HTTPException):
        service.close_request(db, req.id, author.id, helper_id=outsider.id)  # not a helper
    service.close_request(db, req.id, author.id, helper.id, "thanks")
    ev = db.query(EventLog).filter_by(type="missingpiece.resolved").one()
    assert ev.payload == {"request_id": req.id, "author_id": author.id, "helper_id": helper.id}


def test_invite_to_group(db, world):
    users, _ = world
    from agora.core import groups
    author = users[0]
    g = groups.create_group(db, "G", author.id)
    req = service.create_request(db, author.id, "x")
    helper = next(u for u in users if u.id in pinged(db, req.id))
    service.respond(db, req.id, helper.id, "help")
    service.invite_to_group(db, req.id, author.id, helper.id, g.id)
    assert groups.is_member(db, g.id, helper.id)


def test_routes_idor_and_agent(client, db, world, make_user):
    users, _ = world
    a, other = users[0], users[9]
    r = client.post("/v1/missingpiece/requests", json={"title": "T", "skills": ["s"]}, headers=auth(a))
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert client.get(f"/v1/missingpiece/requests/{rid}", headers=auth(other)).status_code in (404,) or other.id in pinged(db, rid)
    stranger = make_user("Stranger")
    assert client.get(f"/v1/missingpiece/requests/{rid}", headers=auth(stranger)).status_code == 404
    assert client.post(f"/v1/missingpiece/requests/{rid}/close", json={}, headers=auth(stranger)).status_code == 404
    assert client.get(f"/v1/missingpiece/requests/{rid}/helpers", headers=auth(stranger)).status_code == 404
    assert client.get("/v1/missingpiece/requests/mine", headers=auth(a)).json()[0]["id"] == rid
    ping_user = next(u for u in users if u.id in pinged(db, rid))
    assert client.get("/v1/missingpiece/inbox", headers=auth(ping_user)).json()[0]["request_id" if False else "id"] == rid
    assert client.post(f"/v1/missingpiece/requests/{rid}/respond", json={"response": "help", "note": "n"},
                       headers=auth(ping_user)).status_code == 200
    assert client.put("/v1/missingpiece/settings", json={"pings_enabled": False}, headers=auth(stranger)).json() == {"pings_enabled": False}
    bot = make_user("Bot", is_agent=True)
    assert client.post("/v1/missingpiece/requests", json={"title": "T"}, headers=auth(bot)).status_code == 403
    assert client.post("/v1/missingpiece/requests", json={"title": "T", "visibility": "x"}, headers=auth(a)).status_code == 400


def test_board_listing(db, world):
    users, _ = world
    service.create_request(db, users[0].id, "public one", visibility="board")
    assert len(service.board(db, users[5].id)) == 1


def test_moderation_rejects(db, world, monkeypatch):
    users, _ = world

    def deny(*t):
        from agora.core.errors import BadRequest
        raise BadRequest("no")
    monkeypatch.setattr(service, "check_text", deny)
    with pytest.raises(HTTPException):
        service.create_request(db, users[0].id, "bad")


def test_export_and_user_deleted(db, world):
    from agora.core import events
    users, _ = world
    req = service.create_request(db, users[0].id, "mine")
    assert api.export_user_data(db, users[0].id)["requests"][0]["id"] == req.id
    events.publish(db, "user.deleted", {"user_id": users[0].id})
    assert api.export_user_data(db, users[0].id)["requests"] == []
    assert pinged(db, req.id) == set()


def test_opportunity_team(db, world):
    users, state = world
    me = users[0]
    o = opportunity.create(db, users[9].id, "grant", "Genomics grant", fields=["genomics"])
    ms = opportunity.matches(db, o.id, me.id)
    assert users[9].id not in {m["user_id"] for m in ms}
    pick = [ms[0]["user_id"], ms[1]["user_id"]]
    res = opportunity.form_team(db, o.id, me.id, pick, "Team A")
    g = db.get(Group, res["group_id"])
    assert g is not None
    from agora.core import groups
    assert not groups.is_member(db, g.id, pick[0])
    opportunity.answer_invite(db, res["invite_ids"][0], pick[0], True)
    opportunity.answer_invite(db, res["invite_ids"][1], pick[1], False)
    assert groups.is_member(db, g.id, pick[0]) and not groups.is_member(db, g.id, pick[1])
    with pytest.raises(HTTPException):
        opportunity.form_team(db, o.id, me.id, ["not-a-match"])
    state["blocked"].add((pick[0], pick[1]))
    with pytest.raises(HTTPException):
        opportunity.form_team(db, o.id, me.id, pick)
    with pytest.raises(HTTPException):
        opportunity.create(db, me.id, "party", "x")


def test_replication_badge(db, world):
    users, _ = world
    owner, r1, r2, r3 = users[:4]
    c = replicate.open_challenge(db, owner.id, "paper", "10.1/x", "Replicate fig 2", code_url="https://git.example/x",
                                 required_agreeing=2)
    h = "a" * 64
    with pytest.raises(HTTPException):
        replicate.submit_result(db, c.id, owner.id, "replicated")
    with pytest.raises(HTTPException):
        replicate.submit_result(db, c.id, r1.id, "replicated", artifact_hashes=["nothex"])
    replicate.submit_result(db, c.id, r1.id, "replicated", "ok", [h])
    with pytest.raises(HTTPException):
        replicate.submit_result(db, c.id, r1.id, "replicated")  # no double counting
    assert api.badges_for(db, "paper", "10.1/x") == []
    replicate.submit_result(db, c.id, r2.id, "partially")
    assert api.badges_for(db, "paper", "10.1/x") == []
    res = replicate.submit_result(db, c.id, r3.id, "replicated")
    assert api.badges_for(db, "paper", "10.1/x") == ["reproducible"]
    with pytest.raises(HTTPException):
        replicate.respond_to_result(db, res.id, r1.id, "hi")
    replicate.respond_to_result(db, res.id, owner.id, "thanks")


def test_opportunity_replication_routes(client, db, world):
    users, _ = world
    a, b = users[0], users[1]
    r = client.post("/v1/missingpiece/opportunities", json={"kind": "job", "title": "Postdoc"}, headers=auth(a))
    assert r.status_code == 201
    assert client.get("/v1/missingpiece/opportunities", headers=auth(b)).json()[0]["title"] == "Postdoc"
    c = client.post("/v1/missingpiece/replications", json={"subject_kind": "post", "subject_id": "p1", "title": "T"},
                    headers=auth(a))
    assert c.status_code == 201
    cid = c.json()["id"]
    assert client.post(f"/v1/missingpiece/replications/{cid}/results", json={"outcome": "replicated"},
                       headers=auth(b)).status_code == 201
    assert client.post(f"/v1/missingpiece/replications/{cid}/close", headers=auth(b)).status_code == 404
