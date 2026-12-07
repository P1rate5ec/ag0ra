from __future__ import annotations

from agora.modules.agents.models import Approval
from tests.conftest import auth


def mk(client, owner, name="A"):
    a = client.post("/v1/byoagent/agents", json={"name": name}, headers=auth(owner)).json()
    t = client.post(f"/v1/byoagent/agents/{a['id']}/tokens", json={"scopes": ["a2a.handshake"]}, headers=auth(owner)).json()
    return a, t["token"]


def send(client, token, target_id, data, method="message/send", task_id=None, rid=1):
    msg = {"role": "user", "parts": [{"data": data}]}
    if task_id:
        msg["taskId"] = task_id
    return client.post(f"/v1/byoagent/a2a/{target_id}", headers={"Authorization": f"Bearer {token}"},
                       json={"jsonrpc": "2.0", "id": rid, "method": method, "params": {"message": msg}}).json()


def test_agent_card_public(client, make_user):
    o = make_user()
    a, _ = mk(client, o)
    card = client.get(f"/v1/byoagent/a2a/{a['id']}/agent-card.json").json()
    assert card["name"] == "A" and card["description"].startswith("AI agent") and a["id"] in card["url"]
    assert card["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    assert o.display_name not in str(card) and o.id not in str(card)
    client.delete(f"/v1/byoagent/agents/{a['id']}", headers=auth(o))
    assert client.get(f"/v1/byoagent/a2a/{a['id']}/agent-card.json").status_code == 404


def test_handshake_bounded_private_and_no_connect(client, make_user, db, monkeypatch):
    o1, o2 = make_user(), make_user()
    _a1, t1 = mk(client, o1, "One")
    a2, _ = mk(client, o2, "Two")
    from agora.modules.agents.models import AgentSettings
    db.add(AgentSettings(user_id=o2.id, ai_opt_in=True, allow_prescreen=True))
    db.commit()
    from agora.modules.profile import api as profile
    monkeypatch.setattr(profile, "agent_profile", lambda db, uid: {"user_id": uid, "topics": ["Genomics", "stats"], "email": "secret@x.org"} if uid == o2.id else {})
    r = send(client, t1, a2["id"], {"topics": ["genomics"], "evil": "x", "goals": "collaborate"})
    task = r["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_WORKING"
    theirs = next(h for h in task["history"] if h["role"] != "agent")["parts"][0]["data"]
    assert theirs == {"topics": ["Genomics", "stats"]} and "secret@x.org" not in str(r)
    mine = next(h for h in task["history"] if h["role"] == "agent")["parts"][0]["data"]
    assert "evil" not in mine
    r2 = send(client, t1, a2["id"], {"topics": ["stats"]}, method="SendMessage", task_id=task["id"])
    assert r2["result"]["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
    r3 = send(client, t1, a2["id"], {"topics": ["x"]}, task_id=task["id"])
    assert r3["error"]["code"] == -32602  # limit reached
    from agora.modules.notifications.models import NotificationItem  # event_log keeps only user_id/kind now
    notes = [{"user_id": n.user_id, "kind": n.kind, "title": n.title, "data": n.data} for n in db.query(NotificationItem)]
    kinds = {(n["user_id"], n["kind"]) for n in notes}
    assert (o1.id, "byoagent.prescreen") in kinds and (o2.id, "byoagent.prescreen") in kinds
    n1 = next(n for n in notes if n["user_id"] == o1.id and n["kind"] == "byoagent.prescreen")
    assert n1["data"]["overlap"]["topics"] and "overlap" not in next(n for n in notes if n["user_id"] == o2.id)["data"]
    assert db.query(Approval).count() == 0  # no connect request, not even a draft
    assert client.get("/v1/byoagent/handshakes", headers=auth(o1)).json()[0]["turns"] == 4


def test_handshake_guards(client, make_user, monkeypatch):
    o1, o2 = make_user(), make_user()
    a1, t1 = mk(client, o1)
    a1b, _ = mk(client, o1, "same owner")
    a2, t2 = mk(client, o2)
    assert send(client, t1, a1b["id"], {})["error"]["code"] == -32001  # same owner
    assert send(client, t1, a1["id"], {})["error"]["code"] == -32001  # itself
    assert send(client, t1, "nope", {})["error"]["code"] == -32001
    from agora.modules.moderation import api as mod
    monkeypatch.setattr(mod, "is_blocked", lambda db, a, b: True)
    assert send(client, t1, a2["id"], {})["error"]["code"] == -32001
    monkeypatch.undo()
    # prescreen switched off by the target owner
    from agora.core import db as core_db
    from agora.modules.agents.models import AgentSettings
    with core_db.session_factory()() as s:
        s.add(AgentSettings(user_id=o2.id, allow_prescreen=False))
        s.commit()
    assert send(client, t1, a2["id"], {})["error"]["code"] == -32001
    # token without scope
    t = client.post(f"/v1/byoagent/agents/{a1['id']}/tokens", json={"scopes": ["groups.read"]}, headers=auth(o1)).json()["token"]
    assert send(client, t, a2["id"], {})["error"]["code"] == -32000
    assert client.post(f"/v1/byoagent/a2a/{a2['id']}", json={}).status_code == 401
    # a third agent cannot read someone else's task
    r = client.post(f"/v1/byoagent/a2a/{a2['id']}", headers={"Authorization": f"Bearer {t2}"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {"id": "missing"}}).json()
    assert r["error"]["code"] == -32001


def test_prescreen_fails_closed_without_explicit_opt_in(client, make_user, db):
    from agora.modules.agents.models import AgentSettings
    from agora.modules.byoagent.models import A2ATask

    o1, o2 = make_user(), make_user()
    _a1, t1 = mk(client, o1)
    a2, _ = mk(client, o2)
    assert send(client, t1, a2["id"], {"topics": ["x"]})["error"]["code"] == -32001  # no settings row at all
    row = AgentSettings(user_id=o2.id)  # a default row (e.g. created by visiting settings) is not an opt-in
    db.add(row)
    db.commit()
    assert send(client, t1, a2["id"], {"topics": ["x"]})["error"]["code"] == -32001
    assert db.query(A2ATask).count() == 0
    row.ai_opt_in = True
    db.commit()
    assert "result" in send(client, t1, a2["id"], {"topics": ["x"]})
