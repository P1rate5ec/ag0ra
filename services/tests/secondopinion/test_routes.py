from agora.core.groups import create_group
from tests.conftest import auth


def test_routes_flow_and_idor(client, db, make_user):
    alice, bob, eve = make_user("Alice"), make_user("Bob"), make_user("Eve")
    bot = make_user("Bot", is_agent=True, owner_user_id=alice.id)
    g = create_group(db, "Lab", alice.id, [bob.id])
    db.commit()
    r = client.post("/v1/secondopinion/escalations", headers=auth(bot),
                    json={"question": "How do I fix drift on my confocal?", "context_kind": "agent", "group_id": g.id})
    assert r.status_code == 201, r.text
    esc = r.json()
    assert esc["requester_id"] == alice.id and esc["agent_id"] == bot.id
    eid = esc["id"]
    assert client.get(f"/v1/secondopinion/escalations/{eid}", headers=auth(eve)).status_code == 404
    teaser = client.get(f"/v1/secondopinion/escalations/{eid}", headers=auth(bob)).json()
    assert teaser["question"] is None and teaser["requires_confidentiality"]
    assert client.get("/v1/secondopinion/inbox", headers=auth(bob)).json()[0]["id"] == eid
    assert client.post(f"/v1/secondopinion/escalations/{eid}/claim", headers=auth(eve), json={"agree_confidentiality": True}).status_code == 404
    r = client.post(f"/v1/secondopinion/escalations/{eid}/claim", headers=auth(bob), json={"agree_confidentiality": True})
    assert r.status_code == 200 and r.json()["question"].startswith("How do I")
    r = client.post(f"/v1/secondopinion/escalations/{eid}/answer", headers=auth(bob), json={"text": "Let it warm up 1h.", "confidence": 0.9})
    assert r.status_code == 200
    # the agent reads the structured answer, but cannot accept (humans only)
    st = client.get(f"/v1/secondopinion/escalations/{eid}", headers=auth(bot)).json()
    assert st["answer"]["text"] == "Let it warm up 1h." and st["answer"]["trusted_for_prompt"] is False
    assert client.post(f"/v1/secondopinion/escalations/{eid}/accept", headers=auth(bot), json={"accepted": True}).status_code == 403
    assert client.post(f"/v1/secondopinion/escalations/{eid}/accept", headers=auth(eve), json={"accepted": True}).status_code == 404
    r = client.post(f"/v1/secondopinion/escalations/{eid}/accept", headers=auth(alice), json={"accepted": True})
    assert r.json()["state"] == "accepted"
    audit = client.get(f"/v1/secondopinion/escalations/{eid}/audit", headers=auth(alice)).json()
    assert [a["action"] for a in audit][:2] == ["escalated", "step_team"]
    assert client.post(f"/v1/secondopinion/escalations/{eid}/report", headers=auth(bob), json={"reason": "spam"}).status_code == 201
    assert client.get("/v1/secondopinion/escalations/mine", headers=auth(alice)).json()[0]["id"] == eid


def test_expert_opt_in_and_credentials(client, db, make_user, monkeypatch):
    ex = make_user("Ex")
    from agora.modules.integrations import api as integ

    monkeypatch.setattr(integ, "works_for", lambda db, uid: [
        {"title": "Cryo-EM of membrane proteins", "abstract": "", "topics": [{"name": "Cryo-electron microscopy", "field": "Biology"}], "year": 2024},
        {"title": "Unrelated poetry", "abstract": "", "topics": [], "year": 2020}])
    r = client.put("/v1/secondopinion/expert", headers=auth(ex), json={"fields": ["cryo-EM membrane proteins"], "price_minor": 0})
    assert r.status_code == 200, r.text
    ev = r.json()["evidence"]
    assert ev["n_works"] == 2 and ev["fields"]["cryo-EM membrane proteins"]["n"] == 1
    other = make_user("Other")
    creds = client.get(f"/v1/secondopinion/experts/{ex.id}", headers=auth(other)).json()
    assert creds["is_registered_expert"] and creds["fields"] == ["cryo-EM membrane proteins"]
    assert client.delete("/v1/secondopinion/expert", headers=auth(ex)).status_code == 204
    assert client.get("/v1/secondopinion/expert", headers=auth(ex)).status_code == 404
