from agora.core import events, groups
from agora.modules.reputation import api, service
from tests.conftest import auth


def test_ladder_and_me(client, make_user):
    u = make_user()
    lad = client.get("/v1/reputation/ladder", headers=auth(u)).json()
    assert len(lad["steps"]) == 25 and lad["steps"][24]["tier"] == "Bombadil" and lad["proposal"] is True
    assert [a["name"] for a in lad["awards"]][:4] == ["The Prime Radiant", "The Vault", "Seldon Crisis", "The Whisper-Ship"]
    me = client.get("/v1/reputation/me", headers=auth(u))
    assert me.status_code == 200 and me.json()["rank"]["name"] == "Scholar · Rama"
    assert me.json()["settings"]["rank_visibility"] == "private" and me.json()["peer_awards_left"] == 3


def test_agents_have_no_rank(client, make_user):
    owner = make_user()
    agent = make_user(is_agent=True, owner_user_id=owner.id)
    assert client.get("/v1/reputation/me", headers=auth(agent)).status_code == 403
    assert client.get(f"/v1/reputation/user/{agent.id}", headers=auth(owner)).status_code == 404
    r = client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": owner.id}, headers=auth(agent))
    assert r.status_code == 403
    r = client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": agent.id}, headers=auth(owner))
    assert r.status_code == 404


def test_visibility_levels(client, db, make_user, monkeypatch):
    owner, viewer = make_user(), make_user()
    service.credit(db, owner.id, 20, "test", "x", from_user_id=make_user().id)
    db.commit()
    hidden = client.get(f"/v1/reputation/user/{owner.id}", headers=auth(viewer)).json()
    assert hidden == {"user_id": owner.id, "visible": False}
    assert client.get(f"/v1/reputation/user/{owner.id}", headers=auth(owner)).json()["visible"] is True
    assert client.put("/v1/reputation/settings", json={"rank_visibility": "connections"}, headers=auth(owner)).status_code == 200
    assert client.get(f"/v1/reputation/user/{owner.id}", headers=auth(viewer)).json()["visible"] is False
    from agora.modules.requests import api as requests_api

    monkeypatch.setattr(requests_api, "are_connected", lambda d, a, b: True)
    shown = client.get(f"/v1/reputation/user/{owner.id}", headers=auth(viewer)).json()
    assert shown["rank"]["name"] == "Scholar · Delta-V" and "radiants" not in shown["rank"]
    client.put("/v1/reputation/settings", json={"rank_visibility": "public"}, headers=auth(owner))
    monkeypatch.setattr(requests_api, "are_connected", lambda d, a, b: False)
    assert client.get(f"/v1/reputation/user/{owner.id}", headers=auth(viewer)).json()["visible"] is True
    bad = client.put("/v1/reputation/settings", json={"rank_visibility": "everyone"}, headers=auth(owner))
    assert bad.status_code == 422


def test_under_review_hides_rank(client, db, make_user):
    owner, viewer, mod = make_user(), make_user(), make_user()
    client.put("/v1/reputation/settings", json={"rank_visibility": "public"}, headers=auth(owner))
    assert client.post(f"/v1/reputation/admin/users/{owner.id}/review", json={"value": True}, headers=auth(viewer)).status_code == 403
    client.post(f"/v1/reputation/admin/users/{owner.id}/review", json={"value": True}, headers=auth(mod, "moderator"))
    out = client.get(f"/v1/reputation/user/{owner.id}", headers=auth(viewer)).json()
    assert out["under_review"] is True and out["rank"] is None


def test_peer_awards_weekly_limit_and_hide(client, db, make_user):
    giver, rec = make_user(), make_user()
    ids = []
    for _ in range(3):
        r = client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": make_user().id}, headers=auth(giver))
        assert r.status_code == 200, r.text
        ids.append(r.json()["id"])
    r = client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": rec.id}, headers=auth(giver))
    assert r.status_code == 429
    assert client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": giver.id},
                       headers=auth(giver)).status_code in (400, 429)


def test_headline_award_rules(client, db, make_user):
    admin, member, outsider, mod = make_user(), make_user(), make_user(), make_user()
    g = groups.create_group(db, "g", admin.id, [member.id, outsider.id])
    db.commit()
    body = {"kind": "prime_radiant", "receiver_id": member.id, "group_id": g.id, "note": "Called the confound early."}
    assert client.post("/v1/reputation/awards", json=body, headers=auth(outsider)).status_code == 403
    no_group = {"kind": "prime_radiant", "receiver_id": member.id}
    assert client.post("/v1/reputation/awards", json=no_group, headers=auth(mod, "moderator")).status_code == 400
    r = client.post("/v1/reputation/awards", json=body, headers=auth(admin))
    assert r.status_code == 200, r.text
    assert api.radiants(db, member.id) == 100
    again = body | {"receiver_id": outsider.id}
    assert client.post("/v1/reputation/awards", json=again, headers=auth(admin)).status_code == 409  # 1 per group/month
    # The Vault: staff only
    v = {"kind": "vault", "receiver_id": member.id, "target_kind": "vault_entry", "target_id": "e1"}
    assert client.post("/v1/reputation/awards", json=v, headers=auth(admin)).status_code == 403
    assert client.post("/v1/reputation/awards", json=v, headers=auth(mod, "moderator")).status_code == 200
    # revoke reverses the Radiants
    aid = r.json()["id"]
    assert client.post(f"/v1/reputation/awards/{aid}/revoke", json={}, headers=auth(admin)).status_code == 403
    assert client.post(f"/v1/reputation/awards/{aid}/revoke", json={"reason": "x"}, headers=auth(mod, "moderator")).status_code == 200
    assert api.radiants(db, member.id) == 25


def test_whisper_ship_needs_accepted_help(client, db, make_user):
    author, helper, mod = make_user(), make_user(), make_user()
    w = {"kind": "whisper_ship", "receiver_id": helper.id, "target_kind": "missingpiece", "target_id": "m1"}
    assert client.post("/v1/reputation/awards", json=w, headers=auth(mod, "moderator")).status_code == 400
    events.publish(db, "missingpiece.resolved", {"request_id": "m1", "author_id": author.id, "helper_id": helper.id})
    db.commit()
    assert client.post("/v1/reputation/awards", json=w, headers=auth(mod, "moderator")).status_code == 200


def test_award_visibility_on_profile(client, db, make_user):
    rec, mod, viewer = make_user(), make_user(), make_user()
    client.put("/v1/reputation/settings", json={"rank_visibility": "public"}, headers=auth(rec))
    aid = client.post("/v1/reputation/awards", json={"kind": "seldon_crisis", "receiver_id": rec.id},
                      headers=auth(mod, "moderator")).json()["id"]
    shown = client.get(f"/v1/reputation/user/{rec.id}", headers=auth(viewer)).json()
    assert [a["name"] for a in shown["awards"]] == ["Seldon Crisis"] and "giver_id" not in shown["awards"][0]
    assert client.post(f"/v1/reputation/awards/{aid}/visibility", json={"visible": False}, headers=auth(viewer)).status_code == 404
    client.post(f"/v1/reputation/awards/{aid}/visibility", json={"visible": False}, headers=auth(rec))
    assert client.get(f"/v1/reputation/user/{rec.id}", headers=auth(viewer)).json()["awards"] == []


def test_group_recognition_off(client, db, make_user):
    admin, member = make_user(), make_user()
    g = groups.create_group(db, "sensitive", admin.id, [member.id])
    db.commit()
    assert client.post(f"/v1/reputation/groups/{g.id}/recognition", json={"enabled": False}, headers=auth(member)).status_code == 403
    assert client.post(f"/v1/reputation/groups/{g.id}/recognition", json={"enabled": False}, headers=auth(admin)).status_code == 200
    r = client.post("/v1/reputation/awards", json={"kind": "peer", "receiver_id": member.id, "group_id": g.id}, headers=auth(admin))
    assert r.status_code == 409
    events.publish(db, "ledger.contribution_confirmed", {"contribution_id": "c", "user_id": member.id, "by": admin.id,
                                                         "group_id": g.id})
    assert api.radiants(db, member.id) == 0


def test_moderator_reverse_and_export(client, db, make_user):
    u, mod = make_user(), make_user()
    c = service.credit(db, u.id, 10, "test", "x", from_user_id=make_user().id)
    db.commit()
    assert client.post(f"/v1/reputation/admin/credits/{c.id}/reverse", json={"reason": "fraud"}, headers=auth(mod, "moderator")).status_code == 200
    assert client.post(f"/v1/reputation/admin/credits/{c.id}/reverse", json={}, headers=auth(mod, "moderator")).status_code == 404
    exp = client.get("/v1/reputation/me/export", headers=auth(u)).json()
    assert exp["radiants"] == 0 and len(exp["credits"]) == 2
