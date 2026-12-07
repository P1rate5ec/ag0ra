"""Wave-3 integration: Tickles on a real group built through the requests + groups routes, with the real moderation
module (blocks and check_text). Nothing is monkeypatched."""
from __future__ import annotations

from agora.core import groups as core_groups
from tests.conftest import auth

T = "/v1/tickles"


def _ok(resp, code: int = 200):
    assert resp.status_code == code, resp.text
    return resp.json()


def _connect(client, a, b) -> None:
    req = _ok(client.post("/v1/requests", json={"to_user_id": b.id, "note": "Tickles?"}, headers=auth(a)), 201)
    _ok(client.post(f"/v1/requests/{req['id']}/accept", headers=auth(b)))


def _group(client, make_user):
    """Ann creates the group; Ben and Cy are invited and accept; Di asks to join and is approved; Eve joins later."""
    ann, ben, cy, di, eve = (make_user(n) for n in ("Ann", "Ben", "Cy", "Di", "Eve"))
    for other in (ben, cy):
        _connect(client, ann, other)
    gid = _ok(client.post("/v1/groups", json={"name": "Dreamers", "member_ids": [ben.id], "ai_policy": "read"}, headers=auth(ann)), 201)["id"]
    inv = _ok(client.post(f"/v1/groups/{gid}/invites", json={"user_id": cy.id}, headers=auth(ann)), 201)
    _ok(client.post(f"/v1/groups/invites/{inv['id']}/accept", headers=auth(cy)))
    jr = _ok(client.post(f"/v1/groups/{gid}/join-requests", json={"note": "I like moons"}, headers=auth(di)), 201)
    _ok(client.post(f"/v1/groups/{gid}/join-requests/{jr['id']}/approve", headers=auth(ann)))
    members = _ok(client.get(f"/v1/groups/{gid}/members", headers=auth(ann)))
    assert {m["user_id"] for m in members} == {ann.id, ben.id, cy.id, di.id}
    return gid, ann, ben, cy, di, eve


def _tickle(client, gid, user, visibility, title="What if the moon had oceans", kind="worldbuilding") -> str:
    body = {"group_id": gid, "title": title, "premise": "Tides twice as high.", "kind": kind, "visibility": visibility}
    return _ok(client.post(T, json=body, headers=auth(user)), 201)["id"]


def _vote(client, pid, user, v="yes"):
    return client.post(f"{T}/proposals/{pid}/vote", json={"vote": v}, headers=auth(user))


def test_public_and_private_tickles_on_a_real_group(client, make_user):
    gid, ann, ben, _cy, _di, eve = _group(client, make_user)
    private, public = _tickle(client, gid, ann, "private"), _tickle(client, gid, ben, "public", title="Is the ansible real yet")
    assert client.post(T, json={"group_id": gid, "title": "Not a member", "visibility": "public"}, headers=auth(eve)).status_code == 404

    # members see both; an outsider sees only the public one, and the private one is 404 on every route
    assert {t["id"] for t in _ok(client.get(f"{T}?group_id={gid}", headers=auth(ben)))["items"]} == {private, public}
    assert [t["id"] for t in _ok(client.get(f"{T}?group_id={gid}", headers=auth(eve)))["items"]] == [public]
    assert [t["id"] for t in _ok(client.get(T, headers=auth(eve)))["items"]] == [public]
    assert _ok(client.get(f"{T}?visibility=private", headers=auth(eve)))["items"] == []
    for method, path, body in (("get", f"{T}/{private}", None), ("get", f"{T}/{private}/proposals", None),
                               ("post", f"{T}/{private}/proposals", {"text": "Let me in."}),
                               ("post", f"{T}/{private}/reality", {"score": 50})):
        r = client.request(method, path, json=body, headers=auth(eve))
        assert r.status_code == 404, (path, r.text)
    inside = _ok(client.post(f"{T}/{private}/proposals", json={"text": "Members only line."}, headers=auth(ben)), 201)
    assert _vote(client, inside["id"], eve).status_code == 404

    # public: the outsider reads and proposes but does not vote
    seen = _ok(client.get(f"{T}/{public}", headers=auth(eve)))
    assert seen["is_member"] is False and seen["member_count"] == 4 and seen["threshold"] == 2
    prop = _ok(client.post(f"{T}/{public}/proposals", json={"text": "Outsider idea."}, headers=auth(eve)), 201)
    assert prop["by_agent"] is False and prop["status"] == "open"
    assert _vote(client, prop["id"], eve).status_code == 403
    assert _ok(_vote(client, prop["id"], ann))["yes"] == 1

    # a block between the outsider and the public tickle's creator hides it (real moderation block route)
    _ok(client.post(f"/v1/moderation/blocks/{eve.id}", headers=auth(ben)), 201)
    assert client.get(f"{T}/{public}", headers=auth(eve)).status_code == 404
    assert client.post(f"{T}/{public}/proposals", json={"text": "Still here?"}, headers=auth(eve)).status_code == 404
    assert _ok(client.get(f"{T}/{public}", headers=auth(ann)))["id"] == public  # members are unaffected


def test_proposal_reaches_canon_at_threshold_and_follows_membership(client, make_user):
    gid, ann, ben, cy, di, eve = _group(client, make_user)
    tid = _tickle(client, gid, ann, "private")
    first = _ok(client.post(f"{T}/{tid}/proposals", json={"text": "Cities float on rafts."}, headers=auth(ben)), 201)
    assert (first["threshold"], first["member_count"], first["yes"]) == (2, 4, 0)
    one = _ok(_vote(client, first["id"], ann))
    assert one["status"] == "open" and one["yes"] == 1 and one["my_vote"] == "yes"
    assert _ok(_vote(client, first["id"], ann))["yes"] == 1  # voting twice does not count twice
    assert _ok(client.get(f"{T}/{tid}", headers=auth(ann)))["canon"] == []
    done = _ok(_vote(client, first["id"], cy))
    assert done["status"] == "accepted" and done["yes"] == 2 and done["canon_id"]
    assert _vote(client, first["id"], di).status_code == 409  # closed
    canon = _ok(client.get(f"{T}/{tid}", headers=auth(di)))["canon"]
    assert [(c["position"], c["text"], c["author_id"], c["proposal_id"]) for c in canon] == [
        (1, "Cities float on rafts.", ben.id, first["id"])]
    assert any(n.get("kind") == "tickles.proposal_accepted" for n in _notifications(client, ben))

    # outvoted: with 4 voters and threshold 2, three no votes make it impossible
    lost = _ok(client.post(f"{T}/{tid}/proposals", json={"text": "The moon is cheese."}, headers=auth(ann)), 201)
    for voter in (ben, cy):
        assert _ok(_vote(client, lost["id"], voter, "no"))["status"] == "open"
    out = _ok(_vote(client, lost["id"], di, "no"))
    assert (out["status"], out["close_reason"]) == ("rejected", "outvoted")

    # a fifth member raises the threshold to 3; someone who leaves stops counting
    _connect(client, ann, eve)
    inv = _ok(client.post(f"/v1/groups/{gid}/invites", json={"user_id": eve.id}, headers=auth(ann)), 201)
    _ok(client.post(f"/v1/groups/invites/{inv['id']}/accept", headers=auth(eve)))
    second = _ok(client.post(f"{T}/{tid}/proposals", json={"text": "Whales learn to sail.", "parent_canon_id": canon[0]["id"]},
                             headers=auth(eve)), 201)
    assert (second["threshold"], second["member_count"]) == (3, 5)
    _ok(_vote(client, second["id"], ann))
    assert _ok(_vote(client, second["id"], ben))["status"] == "open"
    _ok(client.post(f"/v1/groups/{gid}/leave", headers=auth(di)))
    assert client.get(f"{T}/{tid}", headers=auth(di)).status_code == 404  # private again for the one who left
    assert _vote(client, second["id"], di).status_code == 404
    final = _ok(_vote(client, second["id"], eve))  # 4 members now: threshold back to 2, already met
    assert final["status"] == "accepted" and final["member_count"] == 4
    page = _ok(client.get(f"{T}/{tid}", headers=auth(ann)))["canon"]
    assert [c["text"] for c in page] == ["Cities float on rafts.", "Whales learn to sail."]
    assert page[1]["parent_canon_id"] == canon[0]["id"] and page[1]["position"] == 2
    by_status = {s: len(_ok(client.get(f"{T}/{tid}/proposals?status={s}", headers=auth(ann)))["items"])
                 for s in ("open", "accepted", "rejected")}
    assert by_status == {"open": 0, "accepted": 2, "rejected": 1}


def _notifications(client, user) -> list[dict]:
    r = client.get("/v1/notifications", headers=auth(user))
    assert r.status_code == 200, r.text
    body = r.json()
    return body if isinstance(body, list) else body.get("items", [])


def test_owner_can_invite_own_agent_into_group(client, make_user):
    gid, ann, *_ = _group(client, make_user)
    agent = _ok(client.post("/v1/byoagent/agents", json={"name": "Scout"}, headers=auth(ann)), 201)
    inv = client.post(f"/v1/groups/{gid}/invites", json={"user_id": agent["user_id"]}, headers=auth(ann))
    assert inv.status_code == 201, inv.text
    _ok(client.post(f"/v1/groups/invites/{inv.json()['id']}/accept", headers=auth(ann)))  # the owner accepts for the agent
    assert agent["user_id"] in {m["user_id"] for m in _ok(client.get(f"/v1/groups/{gid}/members", headers=auth(ann)))}


def test_agent_member_may_propose_but_never_votes(client, make_user, db):
    gid, ann, ben, cy, _di, _eve = _group(client, make_user)
    agent = _ok(client.post("/v1/byoagent/agents", json={"name": "Scout"}, headers=auth(ann)), 201)
    bot = auth(agent["user_id"])
    core_groups.add_member(db, gid, agent["user_id"])  # shortcut; the invite route also works now (W3-DEF-31 fixed)
    db.commit()
    members = {m["user_id"]: m for m in _ok(client.get(f"/v1/groups/{gid}/members", headers=auth(ann)))}
    assert members[agent["user_id"]]["is_agent"] is True and len(members) == 5

    tid = _tickle(client, gid, ann, "private", title="Is the ansible real yet", kind="scifi_real")
    detail = _ok(client.get(f"{T}/{tid}", headers=bot))  # the agent is a member and may read
    assert detail["member_count"] == 4 and detail["threshold"] == 2  # but is not a voter
    prop = _ok(client.post(f"{T}/{tid}/proposals", json={"text": "Entanglement relays by 2090."}, headers=bot), 201)
    assert prop["by_agent"] is True and prop["member_count"] == 4
    assert client.post(f"{T}/proposals/{prop['id']}/vote", json={"vote": "yes"}, headers=bot).status_code == 403
    assert client.post(f"{T}/{tid}/reality", json={"score": 90}, headers=bot).status_code == 403
    still = _ok(client.get(f"{T}/{tid}/proposals", headers=auth(ben)))["items"][0]
    assert still["status"] == "open" and still["yes"] == 0 and still["no"] == 0
    _ok(_vote(client, prop["id"], ben))
    accepted = _ok(_vote(client, prop["id"], cy))  # humans decide
    assert accepted["status"] == "accepted"
    canon = _ok(client.get(f"{T}/{tid}", headers=auth(ann)))["canon"]
    assert canon[0]["by_agent"] is True and canon[0]["author_id"] == agent["user_id"]
    assert _ok(client.post(f"{T}/{tid}/reality", json={"score": 30}, headers=auth(ben)))["reality_meter"] == {"median": 30, "count": 1}


def test_moderation_check_text_refuses_bad_proposals_and_tickles(client, make_user):
    gid, ann, ben, *_ = _group(client, make_user)
    tid = _tickle(client, gid, ann, "public")
    for text in ("Then everyone tells the tide to kill yourself.",
                 "Add me on telegram @moonfan99 or mail moon@example.org for the real canon."):
        r = client.post(f"{T}/{tid}/proposals", json={"text": text}, headers=auth(ben))
        assert r.status_code == 400, r.text
    assert _ok(client.get(f"{T}/{tid}/proposals", headers=auth(ann)))["items"] == []
    bad = {"group_id": gid, "title": "A fine title", "premise": "go die " * 3, "kind": "hypothetical", "visibility": "public"}
    assert client.post(T, json=bad, headers=auth(ann)).status_code == 400
    assert client.post(T, json={**bad, "title": "kys everyone", "premise": ""}, headers=auth(ann)).status_code == 400
    assert len(_ok(client.get(f"{T}?group_id={gid}", headers=auth(ann)))["items"]) == 1
    ok = _ok(client.post(f"{T}/{tid}/proposals", json={"text": "Mail the lighthouse keeper at keeper@example.org."},
                         headers=auth(ben)), 201)  # one contact detail alone is allowed
    assert ok["status"] == "open"
