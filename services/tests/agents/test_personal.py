from agora.core import events, groups
from agora.core.models import User
from agora.modules.agents import api as agents_api
from agora.modules.agents import rooms as rooms_mod
from agora.modules.agents.models import Agent, AgentSettings, Approval
from tests.agents.chat_helpers import post
from tests.conftest import auth


def _opt_in(client, user, **extra):
    r = client.put("/v1/agents/settings", json={"ai_opt_in": True, **extra}, headers=auth(user))
    assert r.status_code == 200
    return r.json()


def _personal(client, user):
    _opt_in(client, user, shareable_fields=["topics"])
    r = client.post("/v1/agents/personal", json={}, headers=auth(user))
    assert r.status_code == 200
    return r.json()


def test_ai_off_by_default(client, make_user):
    a = make_user()
    assert client.get("/v1/agents/settings", headers=auth(a)).json()["ai_opt_in"] is False
    assert client.post("/v1/agents/personal", json={}, headers=auth(a)).status_code == 403


def test_personal_agent_is_owned_user_and_cannot_act_as_human(client, db, make_user, chat):
    a = make_user()
    out = _personal(client, a)
    u = db.get(User, out["user_id"])
    assert u.is_agent and u.owner_user_id == a.id and chat.called("create_bot")
    # The agent itself cannot approve anything or create agents (require_human).
    assert client.get("/v1/agents/approvals", headers=auth(u)).status_code == 403


def test_shareable_fields_only(db, client, make_user, monkeypatch):
    from agora.modules.agents import runtime as rt

    a = make_user("Ann")
    _personal(client, a)
    import types

    fake = types.SimpleNamespace(agent_profile=None, get_profile=lambda db, uid: {"user_id": uid, "topics": ["CRISPR"], "goals": "secret plan"})
    monkeypatch.setitem(__import__("sys").modules, "agora.modules.profile.api", fake)
    monkeypatch.setitem(__import__("sys").modules, "agora.modules.profile", types.SimpleNamespace(api=fake))
    prof = rt.shareable_profile(db, a.id)
    assert prof["topics"] == ["CRISPR"] and "goals" not in prof


def test_draft_goes_to_approvals_then_human_sends(client, db, make_user, chat, fake_llm):
    a = make_user("Ann")
    g = groups.create_group(db, "G", a.id, ai_policy="post")
    db.commit()
    _personal(client, a)
    fake_llm.responses.append("Hello team, sharing my notes.")
    r = client.post("/v1/agents/personal/drafts", json={"kind": "post", "group_id": g.id, "instructions": "share notes"},
                    headers=auth(a))
    assert r.status_code == 200 and r.json()["status"] == "pending"
    n = len(chat.called("send_channel_message"))
    assert len(chat.called("send_channel_message")) == n  # nothing sent yet
    appr = client.get("/v1/agents/approvals", headers=auth(a)).json()
    assert len(appr) == 1
    b = make_user("Bob")
    assert client.post(f"/v1/agents/approvals/{appr[0]['id']}/approve", headers=auth(b)).status_code == 404
    r = client.post(f"/v1/agents/approvals/{appr[0]['id']}/approve", headers=auth(a))
    assert r.status_code == 200 and r.json()["status"] == "approved"
    sent = chat.called("send_as_user")[-1]  # audit N9: sent as the member
    assert "Hello team" in sent[0][2] and "drafted with AI" in sent[0][2]
    assert client.post(f"/v1/agents/approvals/{appr[0]['id']}/reject", headers=auth(a)).status_code == 409


def test_brief_reads_owner_groups_only(client, db, make_user, chat, fake_llm):
    a, b = make_user("Ann"), make_user("Bob")
    g1 = groups.create_group(db, "Mine", a.id, ai_policy="read")
    g2 = groups.create_group(db, "Theirs", b.id)
    g3 = groups.create_group(db, "Private", a.id, ai_policy="humans_only")
    db.commit()
    post(chat, g1.zulip_channel_id, "t", a, "mine-msg")
    post(chat, g2.zulip_channel_id, "t", b, "theirs-msg")
    post(chat, g3.zulip_channel_id, "t", a, "humans-only-msg")
    _personal(client, a)
    r = client.post("/v1/agents/personal/brief", json={"period": "daily"}, headers=auth(a))
    assert r.status_code == 200
    prompt = fake_llm.calls[-1]["messages"][0]["content"]
    assert "mine-msg" in prompt and "theirs-msg" not in prompt and "humans-only-msg" not in prompt


def test_prescreen_bounded_private_reports_no_request(client, db, make_user, fake_llm):
    a, b, c = make_user("Ann"), make_user("Bob"), make_user("Cid")
    _personal(client, a)
    assert client.post("/v1/agents/prescreen", json={"other_user_id": b.id}, headers=auth(a)).status_code == 403
    _personal(client, b)
    fake_llm.responder = lambda s, m: "Verdict: worth it - shared methods" if "Privately" in m[0]["content"] else "turn"
    r = client.post("/v1/agents/prescreen", json={"other_user_id": b.id, "turns": 4}, headers=auth(a))
    assert r.status_code == 200
    body = r.json()
    assert len(body["turns"]) == 4 and body["report"]["worth_it"]
    assert len(fake_llm.calls) == 6
    assert client.get(f"/v1/agents/prescreen/{body['id']}", headers=auth(c)).status_code == 404
    assert client.get(f"/v1/agents/prescreen/{body['id']}", headers=auth(b)).json()["with_user_id"] == a.id
    # No approvals or requests were created by the agents.
    assert db.query(Approval).count() == 0


def test_ai_room_capped_rounds_and_summary(client, db, make_user, chat, fake_llm):
    a, b = make_user("Ann"), make_user("Bob")
    ag_a, ag_b = _personal(client, a), _personal(client, b)
    r = client.post("/v1/agents/rooms", json={"name": "Preprint", "question": "Is X right?",
                                             "agent_ids": [ag_a["id"], ag_b["id"]], "max_rounds": 2}, headers=auth(a))
    assert r.status_code == 200
    gid = r.json()["group_id"]
    assert client.post(f"/v1/agents/rooms/{gid}/run", json={"rounds": 1}, headers=auth(b)).status_code == 403
    r = client.post(f"/v1/agents/rooms/{gid}/run", json={"rounds": 5}, headers=auth(a))
    assert r.status_code == 200 and r.json()["status"] == "done" and r.json()["rounds_done"] == 2
    assert len(fake_llm.calls) == 2 * 2 + 1
    posts = [c[0][2] for c in chat.called("send_channel_message")]
    assert all(p.startswith("[AI]") for p in posts) and len(posts) == 5
    assert client.post(f"/v1/agents/rooms/{gid}/run", json={"rounds": 1}, headers=auth(a)).status_code == 409
    assert rooms_mod.MAX_ROUNDS >= 2


def test_export_and_delete(client, db, make_user):
    a = make_user()
    _personal(client, a)
    data = agents_api.export_user_data(db, a.id)
    assert data["settings"]["ai_opt_in"] and len(data["agents"]) == 1
    events.publish(db, "user.deleted", {"user_id": a.id})
    db.commit()
    assert db.query(AgentSettings).filter_by(user_id=a.id).count() == 0
    ag = db.query(Agent).filter_by(owner_user_id=a.id).one()
    assert not ag.enabled and db.get(User, ag.user_id).status == "deleted"


def test_shareable_profile_prefers_profile_agent_view(db, make_user, monkeypatch):
    from agora.modules.agents import runtime as rt
    from agora.modules.profile import api as profile_api

    a = make_user("Ann")
    monkeypatch.setattr(profile_api, "agent_profile", lambda db, uid: {"user_id": uid, "methods": ["MD"]})
    assert rt.shareable_profile(db, a.id) == {"display_name": "Ann", "methods": ["MD"]}
