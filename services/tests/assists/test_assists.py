import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.modules.assists import api
from tests.conftest import auth

T = "Reviewed my mixed-effects model and found the missing random slope; that unblocked the whole revision."


def test_give_seals_and_verifies(db, make_user):
    a, b = make_user(), make_user()
    out = api.give(db, a.id, b.id, T, "paper", "10.1/x", link="10.1/x")
    assert out["seal_id"] and out["status"] == "pending"
    v = api.verify(db, out["id"])
    assert v["ok"] and v["hash_ok"] and v["seal_ok"] is True


def test_rules(db, make_user):
    a, b = make_user(), make_user()
    with pytest.raises(HTTPException):
        api.give(db, a.id, a.id, T)
    with pytest.raises(HTTPException):
        api.give(db, a.id, b.id, "thanks!")
    agent = make_user(is_agent=True)
    with pytest.raises(HTTPException) as e:
        api.give(db, agent.id, b.id, T)
    assert e.value.status_code == 403
    api.give(db, a.id, b.id, T)
    with pytest.raises(HTTPException) as e:
        api.give(db, a.id, b.id, T)
    assert e.value.status_code == 409


def test_rate_limit(db, make_user):
    a = make_user()
    for _ in range(5):
        api.give(db, a.id, make_user().id, T)
    with pytest.raises(HTTPException) as e:
        api.give(db, a.id, make_user().id, T)
    assert e.value.status_code == 429


def test_reciprocal_and_group(db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    first = api.give(db, a.id, b.id, T)
    second = api.give(db, b.id, a.id, T)
    assert second["reciprocal"] and second["weight"] == 0.25
    groups.create_group(db, "g", a.id, [c.id])
    third = api.give(db, a.id, c.id, T)
    assert third["same_group"] and third["weight"] == 0.5
    assert first["id"]


def test_routes_flow_and_ownership(client, db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    r = client.post("/v1/assists", json={"receiver_id": b.id, "text": T, "context_kind": "project"}, headers=auth(a))
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    assert client.get(f"/v1/assists/user/{b.id}", headers=auth(c)).json()["count"] == 0
    assert client.post(f"/v1/assists/{aid}/respond", json={"accept": True}, headers=auth(c)).status_code == 404
    assert client.get(f"/v1/assists/{aid}/verify", headers=auth(c)).status_code == 404
    assert client.post(f"/v1/assists/{aid}/respond", json={"accept": True, "visible": True}, headers=auth(b)).status_code == 200
    s = client.get(f"/v1/assists/user/{b.id}", headers=auth(c)).json()
    assert s["count"] == 1 and s["by_kind"] == {"project": 1}
    assert client.get(f"/v1/assists/{aid}/verify", headers=auth(c)).json()["ok"]
    client.post(f"/v1/assists/{aid}/visibility", json={"visible": False}, headers=auth(b))
    assert client.get(f"/v1/assists/user/{b.id}", headers=auth(c)).json()["count"] == 0


def test_user_deleted(db, make_user):
    from agora.core import events

    a, b = make_user(), make_user()
    api.give(db, a.id, b.id, T)
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert api.export_user_data(db, b.id)["assists_received"] == []


def test_accept_publishes_assists_accepted_with_weight(db, make_user, monkeypatch):
    from agora.core import events

    seen: list[tuple[str, dict]] = []
    real = events.publish
    monkeypatch.setattr(events, "publish", lambda d, t, p=None: (seen.append((t, p or {})), real(d, t, p)))
    a, b, c = make_user(), make_user(), make_user()
    first = api.give(db, a.id, b.id, T)
    from agora.modules.assists import service

    service.respond(db, first["id"], b.id, accept=True)
    second = api.give(db, a.id, c.id, T)
    service.respond(db, second["id"], c.id, accept=False)
    kinds = [t for t, _ in seen if t.startswith("assists.")]
    assert kinds == ["assists.given", "assists.accepted", "assists.given", "assists.declined"]
    accepted = next(p for t, p in seen if t == "assists.accepted")
    assert accepted["receiver_id"] == b.id and accepted["giver_id"] == a.id and accepted["weight"] == 1.0
