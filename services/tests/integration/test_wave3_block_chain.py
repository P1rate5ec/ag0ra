"""Wave-3 integration: after A blocks B, B cannot reach A through any of requests, groups, missing piece,
passport standing terms or escrow (each module asks moderation.api itself). Real modules through the HTTP API."""
from __future__ import annotations

from tests.conftest import auth

TERMS = {"offers": [{"request_type": "dataset_question", "description": "Ask about my data", "price_minor": 0,
                     "currency": "USD", "response_hours": 48}]}


def _deal(seller_id: str) -> dict:
    return {"seller_id": seller_id, "title": "Re-run", "purpose": "analysis",
            "milestones": [{"amount_minor": 5_000, "description": "code"}]}


def test_block_cuts_every_channel_between_two_users(client, make_user):
    a, b, c = make_user("Ada"), make_user("Bo"), make_user("Cy")
    ha, hb, hc = auth(a), auth(b), auth(c)

    # before the block: A and B are connected, A's things are reachable for B
    req = client.post("/v1/requests", json={"to_user_id": a.id, "note": "Shall we talk?"}, headers=hb).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=ha).status_code == 200
    assert client.get("/v1/requests/connections", headers=hb).json() == [a.id]
    group = client.post("/v1/groups", json={"name": "Ada's lab"}, headers=ha).json()
    mp = client.post("/v1/missingpiece/requests", headers=ha,
                     json={"title": "Need a statistician", "description": "mixed models", "visibility": "board"})
    assert mp.status_code == 201, mp.text
    assert client.put(f"/v1/passport/terms/user/{a.id}", json=TERMS, headers=ha).status_code == 200
    assert mp.json()["id"] in str(client.get("/v1/missingpiece/board", headers=hb).json())
    assert client.get(f"/v1/passport/terms/user/{a.id}", headers=hb).status_code == 200
    draft = client.post("/v1/escrow/deals", json=_deal(a.id), headers=hb)
    assert draft.status_code == 200, draft.text

    # A blocks B
    assert client.post(f"/v1/moderation/blocks/{b.id}", headers=ha).status_code == 201
    assert [x["blocked_id"] for x in client.get("/v1/moderation/blocks", headers=ha).json()] == [b.id]
    assert client.get("/v1/moderation/blocks", headers=hb).json() == []  # B is not told

    # requests: the connection is gone in both directions and neither side can send a new request
    assert client.get("/v1/requests/connections", headers=ha).json() == []
    assert client.get("/v1/requests/connections", headers=hb).json() == []
    for sender, target in ((hb, a), (ha, b)):
        r = client.post("/v1/requests", json={"to_user_id": target.id, "note": "again?"}, headers=sender)
        assert r.status_code in (403, 404), r.text
    assert client.get("/v1/requests/incoming", headers=ha).json() == []

    # groups: B cannot ask to join A's group and A cannot invite B
    assert client.post(f"/v1/groups/{group['id']}/join-requests", json={"note": "let me in"},
                       headers=hb).status_code in (403, 404)
    assert client.post(f"/v1/groups/{group['id']}/invites", json={"user_id": b.id}, headers=ha).status_code in (403, 404)
    assert client.post("/v1/groups", json={"name": "Bo's trap", "member_ids": [a.id]}, headers=hb).status_code in (403, 404)

    # missing piece: A's open request disappears from B's board (C still sees it)
    assert mp.json()["id"] not in str(client.get("/v1/missingpiece/board", headers=hb).json())
    assert mp.json()["id"] in str(client.get("/v1/missingpiece/board", headers=hc).json())
    mp_b = client.post("/v1/missingpiece/requests", headers=hb, json={"title": "Bo needs help", "visibility": "board"})
    assert mp_b.status_code == 201, mp_b.text
    assert mp_b.json()["id"] not in str(client.get("/v1/missingpiece/board", headers=ha).json())
    assert a.id not in str(client.get(f"/v1/missingpiece/requests/{mp_b.json()['id']}/helpers", headers=hb).json())

    # passport standing terms: hidden from B, still there for C
    assert client.get(f"/v1/passport/terms/user/{a.id}", headers=hb).status_code == 404
    assert client.get(f"/v1/passport/terms/user/{a.id}", headers=hc).status_code == 200

    # escrow: no new deal in either direction
    assert client.post("/v1/escrow/deals", json=_deal(a.id), headers=hb).status_code == 403
    assert client.post("/v1/escrow/deals", json=_deal(b.id), headers=ha).status_code == 403
    assert client.post("/v1/escrow/deals", json=_deal(a.id), headers=hc).status_code == 200

    # unblocking restores reachability (the dropped connection does not come back by itself)
    assert client.delete(f"/v1/moderation/blocks/{b.id}", headers=ha).json()["removed"]
    assert client.get(f"/v1/passport/terms/user/{a.id}", headers=hb).status_code == 200
    assert client.get("/v1/requests/connections", headers=hb).json() == []
    assert client.post("/v1/requests", json={"to_user_id": a.id, "note": "sorry"}, headers=hb).status_code == 201
