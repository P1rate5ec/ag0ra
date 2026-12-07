"""Black-box helpers for acceptance tests: everything goes through the HTTP API."""
from __future__ import annotations

import base64
import hashlib

from tests.conftest import auth

H = "a" * 64
PK = base64.b64encode(b"k" * 32).decode()
ENV = {"v": 1, "epk": PK, "nonce": "bm9uY2U=", "ct": "Y3Q="}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def ok(resp, *codes: int):
    allowed = codes or (200, 201)
    assert resp.status_code in allowed, f"{resp.request.method} {resp.request.url} -> {resp.status_code} {resp.text[:400]}"
    return resp.json() if resp.content else None


def make_group(client, owner, name="Lab", member_ids=None, **kw) -> dict:
    body = {"name": name, "member_ids": [m.id for m in (member_ids or [])], **kw}
    return ok(client.post("/v1/groups", json=body, headers=auth(owner)))


def onboard(client, user, **fields) -> None:
    ok(client.patch("/v1/profile/me", json=fields, headers=auth(user)))


def connect(client, a, b, note="hi") -> dict:
    req = ok(client.post("/v1/requests", json={"to_user_id": b.id, "note": note}, headers=auth(a)))
    acc = ok(client.post(f"/v1/requests/{req['id']}/accept", headers=auth(b)))
    return {"request": req, "accept": acc}


def seed_world(client, a, c) -> dict[str, str]:
    """Create one private object of each kind owned by `a` (with `c` as the counterpart). Returns param-name -> id."""
    ids: dict[str, str] = {"user_id": a.id}

    def grab(key, resp, field="id"):
        if resp.status_code in (200, 201):
            body = resp.json()
            if isinstance(body, dict):
                for f in (field, "id"):
                    if f in body and isinstance(body[f], str):
                        ids[key] = body[f]
                        return body
        return None

    req = grab("request_id", client.post("/v1/requests", json={"to_user_id": c.id, "note": "private note"}, headers=auth(a)))
    if req:
        acc = client.post(f"/v1/requests/{req['id']}/accept", headers=auth(c))
        body = acc.json() if acc.status_code == 200 else {}
        iv = body.get("interview_id") or (body.get("interview") or {}).get("id")
        if iv:
            ids["interview_id"] = iv
    g = grab("group_id", client.post("/v1/groups", json={"name": "Secret lab", "member_ids": [c.id]}, headers=auth(a)))
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(a))
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(c))
    e = grab("entry_id", client.post("/v1/vault/entries", json={
        "ciphertext": "Y2lwaGVy", "nonce": "bm9uY2U=", "owner_wrapped_key": ENV, "sha256": H}, headers=auth(a)))
    if e:
        grab("share_id", client.post(f"/v1/vault/entries/{e['id']}/shares", json={
            "recipient_id": c.id, "wrapped_key": ENV}, headers=auth(a)))
    grab("seal_id", client.post("/v1/seal/hash", json={"sha256": sha("seal")}, headers=auth(a)), "seal_id")
    grab("record_id", client.post("/v1/ipregistry/records", json={
        "kind": "idea", "title": "Secret idea", "sha256": sha("rec"), "license": "CC-BY-4.0"}, headers=auth(a)))
    grab("dead_end_id", client.post("/v1/feed/dead-ends", json={"title": "Private dead end"}, headers=auth(a)))
    grab("request_id_mp", client.post("/v1/missingpiece/requests", json={"title": "Need a stats person"}, headers=auth(a)))
    grab("room_id", client.post("/v1/paperrooms", json={"identifier": "10.1000/xyz"}, headers=auth(a)))
    grab("bot_id", client.post("/v1/bots", json={"name": "mybot", "webhook_url": "https://bot.example.org/hook"}, headers=auth(a)))
    if g:
        gid = g["id"]
        grab("agreement_id", client.post("/v1/ledger/agreements", json={"group_id": gid}, headers=auth(a)))
        grab("contribution_id", client.post("/v1/ledger/contributions", json={
            "group_id": gid, "subject_id": "paper1", "kind": "analysis"}, headers=auth(a)))
        grab("proposal_id", client.post(f"/v1/governance/groups/{gid}/proposals", json={
            "action": "custom", "title": "Secret vote"}, headers=auth(a)))
        cat = client.get("/v1/workspaces/catalog", headers=auth(a)).json()
        PLAN, TEMPLATE = cat["plans"][0]["id"], cat["templates"][0]["id"]
        grab("workspace_id", client.post(f"/v1/workspaces/groups/{gid}", json={
            "region": "ewr", "plan": PLAN, "template": TEMPLATE, "admin_keys": [{"user_id": a.id, "public_key": PK}]}, headers=auth(a)))
        w = client.get(f"/v1/payments/groups/{gid}/wallet", headers=auth(a))
        if w.status_code == 200:
            ids["wallet_id"] = w.json().get("id") or w.json().get("wallet_id") or ""
    grab("deal_id", client.post("/v1/escrow/deals", json={
        "seller_id": c.id, "title": "Secret deal", "milestones": [{"title": "m1", "amount_minor": 1000}]}, headers=auth(a)))
    for u in (a, c):
        client.put("/v1/agents/settings", json={"ai_opt_in": True, "allow_prescreen": True}, headers=auth(u))
        client.post("/v1/agents/personal", json={"name": "helper"}, headers=auth(u))
    grab("prescreen_id", client.post("/v1/agents/prescreen", json={"other_user_id": c.id}, headers=auth(a)))
    grab("dispute_id", client.post("/v1/governance/disputes", json={
        "subject_kind": "group", "subject_id": ids.get("group_id", "x"), "parties": [a.id, c.id],
        "statement": "Secret vote dispute", "group_id": ids.get("group_id")}, headers=auth(a)))
    return {k: v for k, v in ids.items() if v}
