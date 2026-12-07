import pytest

from agora.core import groups as core
from agora.modules.groups import service
from tests.conftest import auth


@pytest.fixture
def connected(monkeypatch):
    pairs: set[frozenset] = set()
    monkeypatch.setattr(service, "are_connected", lambda db, a, b: frozenset((a, b)) in pairs)
    return pairs


@pytest.fixture
def blocks(monkeypatch):
    pairs: set[frozenset] = set()
    monkeypatch.setattr(service, "is_blocked", lambda db, a, b: frozenset((a, b)) in pairs)
    return pairs


def test_create_list_get_members(client, make_user, connected, chat):
    a, b = make_user("Ada"), make_user("Bo")
    connected.add(frozenset((a.id, b.id)))
    r = client.post("/v1/groups", json={"name": "Stats", "member_ids": [b.id]}, headers=auth(a))
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["my_role"] == "admin" and g["member_count"] == 2 and g["max_members"] == 12
    assert chat.called("create_private_channel")
    assert g["chat_channel_id"]  # LIVE-052: clients link "Open in chat" to the group's channel
    assert client.get(f"/v1/groups/{g['id']}", headers=auth(b)).json()["chat_channel_id"] == g["chat_channel_id"]
    assert [x["id"] for x in client.get("/v1/groups", headers=auth(b)).json()] == [g["id"]]
    members = client.get(f"/v1/groups/{g['id']}/members", headers=auth(b)).json()
    assert {m["display_name"] for m in members} == {"Ada", "Bo"}


def test_create_requires_connection_and_cap(client, make_user, connected):
    a, b, c = make_user(), make_user(), make_user()
    assert client.post("/v1/groups", json={"name": "x", "member_ids": [b.id]}, headers=auth(a)).status_code == 403
    connected.update({frozenset((a.id, b.id)), frozenset((a.id, c.id))})
    r = client.post("/v1/groups", json={"name": "x", "member_ids": [b.id, c.id], "max_members": 2}, headers=auth(a))
    assert r.status_code == 409


def test_non_member_cannot_read(client, make_user, connected):
    a, b = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(a)).json()["id"]
    assert client.get(f"/v1/groups/{gid}", headers=auth(b)).status_code == 403
    assert client.get(f"/v1/groups/{gid}/members", headers=auth(b)).status_code == 403
    assert client.patch(f"/v1/groups/{gid}", json={"name": "y"}, headers=auth(b)).status_code == 403


def test_invite_flow_and_blocks(client, make_user, connected, blocks):
    a, b, c = make_user(), make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(a)).json()["id"]
    assert client.post(f"/v1/groups/{gid}/invites", json={"user_id": b.id}, headers=auth(a)).status_code == 403
    connected.add(frozenset((a.id, b.id)))
    r = client.post(f"/v1/groups/{gid}/invites", json={"user_id": b.id}, headers=auth(a))
    assert r.status_code == 201
    inv = r.json()["id"]
    assert client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(c)).status_code == 404
    assert client.get("/v1/groups/invites/mine", headers=auth(b)).json()[0]["group_name"] == "x"
    assert client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(b)).status_code == 200
    connected.add(frozenset((a.id, c.id)))
    blocks.add(frozenset((a.id, c.id)))
    assert client.post(f"/v1/groups/{gid}/invites", json={"user_id": c.id}, headers=auth(a)).status_code == 403


def test_join_request_approval_bypasses_connection(client, make_user, connected, db):
    a, b = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(a)).json()["id"]
    rid = client.post(f"/v1/groups/{gid}/join-requests", json={"note": "hi"}, headers=auth(b)).json()["id"]
    assert client.get(f"/v1/groups/{gid}/join-requests", headers=auth(b)).status_code == 403
    pending = client.get(f"/v1/groups/{gid}/join-requests", headers=auth(a)).json()
    assert pending[0]["note"] == "hi"
    assert client.post(f"/v1/groups/{gid}/join-requests/{rid}/approve", headers=auth(b)).status_code == 403
    assert client.post(f"/v1/groups/{gid}/join-requests/{rid}/approve", headers=auth(a)).status_code == 200
    assert core.is_member(db, gid, b.id)


def test_roles_leave_remove_archive(client, make_user, connected, db):
    a, b = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(a)).json()["id"]
    rid = client.post(f"/v1/groups/{gid}/join-requests", json={}, headers=auth(b)).json()["id"]
    client.post(f"/v1/groups/{gid}/join-requests/{rid}/approve", headers=auth(a))
    assert client.post(f"/v1/groups/{gid}/leave", headers=auth(a)).status_code == 409  # only admin
    assert client.put(f"/v1/groups/{gid}/members/{b.id}/role", json={"role": "admin"}, headers=auth(a)).status_code == 200
    assert client.post(f"/v1/groups/{gid}/leave", headers=auth(a)).status_code == 200
    assert client.delete(f"/v1/groups/{gid}/members/{a.id}", headers=auth(a)).status_code == 403
    assert client.post(f"/v1/groups/{gid}/archive", headers=auth(b)).json()["status"] == "archived"
    assert client.get("/v1/groups", headers=auth(b)).json() == []
    assert client.post(f"/v1/groups/{gid}/join-requests", json={}, headers=auth(a)).status_code == 404


def test_ai_policy_and_agents(client, make_user, connected, db):
    a = make_user()
    agent = make_user("Bot", is_agent=True, owner_user_id=a.id)
    gid = client.post("/v1/groups", json={"name": "x", "ai_policy": "post", "confirm_post": True}, headers=auth(a)).json()["id"]
    connected.add(frozenset((a.id, agent.id)))
    inv = client.post(f"/v1/groups/{gid}/invites", json={"user_id": agent.id}, headers=auth(a)).json()["id"]
    assert client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(a)).status_code == 200
    assert core.is_member(db, gid, agent.id)
    assert client.put(f"/v1/groups/{gid}/members/{agent.id}/role", json={"role": "admin"}, headers=auth(a)).status_code == 403
    assert client.put(f"/v1/groups/{gid}/ai-policy", json={"ai_policy": "humans_only"}, headers=auth(agent)).status_code == 403
    assert client.put(f"/v1/groups/{gid}/ai-policy", json={"ai_policy": "humans_only"}, headers=auth(a)).status_code == 200
    db.expire_all()
    assert not core.is_member(db, gid, agent.id)
    assert client.post(f"/v1/groups/{gid}/invites", json={"user_id": agent.id}, headers=auth(a)).status_code == 403
    assert client.put(f"/v1/groups/{gid}/ai-policy", json={"ai_policy": "bogus"}, headers=auth(a)).status_code == 400


def test_create_with_ai_posting_needs_separate_opt_in(client, make_user):
    a = make_user()
    r = client.post("/v1/groups", json={"name": "x", "ai_policy": "post"}, headers=auth(a))
    assert r.status_code == 422 and "confirm_post" in r.text
    r = client.post("/v1/groups", json={"name": "x", "ai_policy": "post", "confirm_post": True}, headers=auth(a))
    assert r.status_code == 201 and r.json()["ai_policy"] == "post"
    assert client.post("/v1/groups", json={"name": "y", "ai_policy": "read"}, headers=auth(a)).status_code == 201
