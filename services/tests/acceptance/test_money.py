"""Acceptance criteria: workspaces (WS-), payments (PAY-), escrow (ESC-), governance (GOV-)."""
from __future__ import annotations

from tests.acceptance.helpers import PK, connect, make_group, ok
from tests.conftest import auth


def _ws(client, a, g):
    cat = ok(client.get("/v1/workspaces/catalog", headers=auth(a)))
    body = {"region": cat["regions"][0]["id"], "plan": cat["plans"][0]["id"], "template": cat["templates"][0]["id"],
            "admin_keys": [{"user_id": a.id, "public_key": PK}]}
    return client.post(f"/v1/workspaces/groups/{g['id']}", json=body, headers=auth(a))


def test_ws_1_non_member_cannot_see_workspace(client, make_user):
    a, b = make_user(), make_user()
    g = make_group(client, a)
    w = ok(_ws(client, a, g))
    wid = w.get("id") or w.get("workspace_id")
    for path in (f"/v1/workspaces/{wid}", f"/v1/workspaces/{wid}/events", f"/v1/workspaces/{wid}/shares",
                 f"/v1/workspaces/groups/{g['id']}"):
        assert client.get(path, headers=auth(b)).status_code in (403, 404), path
    assert client.post(f"/v1/workspaces/{wid}/export", headers=auth(b)).status_code in (403, 404)


def test_ws_2_end_needs_explicit_confirmation(client, make_user):
    a = make_user()
    g = make_group(client, a, name="Exact Name")
    w = ok(_ws(client, a, g))
    wid = w.get("id") or w.get("workspace_id")
    client.post(f"/v1/workspaces/{wid}/end", headers=auth(a))
    r = client.post(f"/v1/workspaces/{wid}/end/confirm", json={"confirm": "wrong"}, headers=auth(a))
    assert r.status_code in (400, 403, 409, 422), r.text
    state = ok(client.get(f"/v1/workspaces/{wid}", headers=auth(a)))
    assert state.get("status") not in ("ended", "destroyed", "deleted"), state


def test_ws_3_unpaid_is_paused_never_deleted(client, make_user, monkeypatch):
    a, admin = make_user(), make_user()
    g = make_group(client, a)
    w = ok(_ws(client, a, g))
    wid = w.get("id") or w.get("workspace_id")
    for _ in range(3):
        client.post("/v1/workspaces/admin/tick", headers=auth(admin, "admin"))
    state = ok(client.get(f"/v1/workspaces/{wid}", headers=auth(a)))
    assert state.get("status") not in ("ended", "destroyed", "deleted"), state


def test_ws_4_agent_cannot_create(client, make_user):
    a = make_user()
    bot = make_user("AI", is_agent=True)
    g = make_group(client, a)
    assert _ws(client, bot, g).status_code in (403, 404)


def test_ws_5_member_can_export(client, make_user):
    a = make_user()
    g = make_group(client, a)
    w = ok(_ws(client, a, g))
    wid = w.get("id") or w.get("workspace_id")
    assert client.post(f"/v1/workspaces/{wid}/export", headers=auth(a)).status_code in (200, 201, 202)


# ---- Payments ------------------------------------------------------------------------------
def test_pay_1_wallet_ledger_members_only(client, make_user):
    a, b = make_user(), make_user()
    g = make_group(client, a)
    w = ok(client.get(f"/v1/payments/groups/{g['id']}/wallet", headers=auth(a)))
    wid = w.get("id") or w.get("wallet_id")
    assert client.get(f"/v1/payments/groups/{g['id']}/wallet", headers=auth(b)).status_code in (403, 404)
    assert client.get(f"/v1/payments/wallets/{wid}/ledger", headers=auth(b)).status_code in (403, 404)


def test_pay_2_agent_cannot_checkout(client, make_user):
    bot = make_user("AI", is_agent=True)
    w = client.get("/v1/payments/me/wallet", headers=auth(bot))
    wid = (w.json() or {}).get("id", "x") if w.status_code == 200 else "x"
    r = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 500}, headers=auth(bot))
    assert r.status_code in (403, 422), r.text


def test_pay_3_unsigned_webhook_rejected(client, make_user):
    r = client.post("/v1/payments/webhooks/stripe", content=b'{"type":"payment_intent.succeeded"}',
                    headers={"Stripe-Signature": "t=1,v1=bad"})
    assert r.status_code in (400, 401, 403, 404, 503), r.text
    r = client.post("/v1/payments/webhooks/fake", content=b'{"type":"paid","amount_minor":100000}')
    assert r.status_code in (400, 401, 403), r.text


def test_pay_4_non_custodial_disclaimer(client, make_user):
    a = make_user()
    text = client.get("/v1/payments/me/wallet", headers=auth(a)).text.lower()
    assert "not" in text and ("custod" in text or "hold" in text), text[:300]


# ---- Escrow --------------------------------------------------------------------------------
def _deal(client, a, c):
    return ok(client.post("/v1/escrow/deals", json={"seller_id": c.id, "title": "Analysis", "milestones": [
        {"title": "m1", "amount_minor": 1000}]}, headers=auth(a)))


def test_esc_1_non_party_cannot_see_deal(client, make_user):
    a, b, c = make_user(), make_user(), make_user()
    d = _deal(client, a, c)
    assert client.get(f"/v1/escrow/deals/{d['id']}", headers=auth(b)).status_code in (403, 404)
    assert client.get(f"/v1/escrow/deals/{d['id']}/audit", headers=auth(b)).status_code in (403, 404)
    assert d["id"] not in client.get("/v1/escrow/deals", headers=auth(b)).text


def test_esc_2_agora_staff_alone_cannot_release(client, make_user):
    a, c, staff = make_user(), make_user(), make_user()
    d = _deal(client, a, c)
    mid = d["milestones"][0]["id"]
    for role in ("admin", "moderator"):
        for path in (f"/v1/escrow/deals/{d['id']}/milestones/{mid}/approve",
                     f"/v1/escrow/deals/{d['id']}/milestones/{mid}/cosign",
                     f"/v1/escrow/deals/{d['id']}/sign", f"/v1/escrow/deals/{d['id']}/fund"):
            r = client.post(path, json={}, headers=auth(staff, role))
            assert r.status_code in (403, 404, 409), (role, path, r.status_code, r.text)


def test_esc_3_agent_cannot_sign_or_fund(client, make_user):
    a = make_user()
    bot = make_user("AI", is_agent=True)
    d = ok(client.post("/v1/escrow/deals", json={"seller_id": a.id, "title": "x", "milestones": [
        {"title": "m", "amount_minor": 100}]}, headers=auth(bot)), 200, 201, 403)
    if d and "id" in d:
        assert client.post(f"/v1/escrow/deals/{d['id']}/sign", headers=auth(bot)).status_code == 403
        assert client.post(f"/v1/escrow/deals/{d['id']}/fund", json={}, headers=auth(bot)).status_code == 403


def test_esc_4_dispute_parties_only(client, make_user):
    a, b, c = make_user(), make_user(), make_user()
    d = _deal(client, a, c)
    r = client.post(f"/v1/escrow/deals/{d['id']}/dispute", json={"statement": "x"}, headers=auth(b))
    assert r.status_code in (403, 404)


def test_esc_5_crypto_never_takes_private_key(client, make_user):
    paths = client.app.openapi()["components"]["schemas"]
    pk = paths.get("PubkeyIn", {}).get("properties", {})
    assert not any("priv" in k or "secret" in k or "seed" in k for k in pk), pk


# ---- Governance ----------------------------------------------------------------------------
def _proposal(client, a, g):
    return ok(client.post(f"/v1/governance/groups/{g['id']}/proposals",
                          json={"action": "custom", "title": "Buy coffee"}, headers=auth(a)))


def test_gov_1_non_member_cannot_vote_or_read(client, make_user):
    a, b, c = make_user(), make_user(), make_user()
    connect(client, a, c)
    g = make_group(client, a, member_ids=[c])
    p = _proposal(client, a, g)
    assert client.post(f"/v1/governance/proposals/{p['id']}/vote", json={"choice": "yes"},
                       headers=auth(b)).status_code in (403, 404)
    assert client.get(f"/v1/governance/proposals/{p['id']}", headers=auth(b)).status_code in (403, 404)


def test_gov_2_agent_cannot_vote(client, make_user):
    a = make_user()
    bot = make_user("AI", is_agent=True)
    g = make_group(client, a)
    p = _proposal(client, a, g)
    assert client.post(f"/v1/governance/proposals/{p['id']}/vote", json={"choice": "yes"},
                       headers=auth(bot)).status_code == 403


def test_gov_3_one_member_one_vote(client, make_user):
    a, c, d = make_user(), make_user(), make_user()
    connect(client, a, c)
    connect(client, a, d)
    g = make_group(client, a, member_ids=[c, d])
    p = _proposal(client, a, g)
    ok(client.post(f"/v1/governance/proposals/{p['id']}/vote", json={"choice": "yes"}, headers=auth(a)))
    r = client.post(f"/v1/governance/proposals/{p['id']}/vote", json={"choice": "yes"}, headers=auth(a))
    body = ok(client.get(f"/v1/governance/proposals/{p['id']}", headers=auth(a)))
    yes = (body.get("tally") or body.get("result") or {}).get("yes")
    assert r.status_code in (400, 409) or yes in (None, 1), (r.status_code, body)


def test_gov_4_dispute_notes_parties_only(client, make_user):
    a, b, c = make_user(), make_user(), make_user()
    disp = ok(client.post("/v1/governance/disputes", json={"subject_kind": "other", "subject_id": "x",
                                                           "parties": [a.id, c.id], "statement": "zq8 secret"},
                          headers=auth(a)))
    assert client.get(f"/v1/governance/disputes/{disp['id']}", headers=auth(b)).status_code in (403, 404)
    assert client.get(f"/v1/governance/disputes/{disp['id']}/notes", headers=auth(b)).status_code in (403, 404)


def test_pay_5_wallet_never_credited_above_checkout(client, make_user):
    """A user who forges a provider webhook (the fake provider's secret is in the source) must not mint money."""
    import hashlib
    import hmac
    import json

    a = make_user()
    w = ok(client.get("/v1/payments/me/wallet", headers=auth(a)))
    wid = w.get("id") or w.get("wallet_id")
    co = ok(client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100, "method": "card"},
                        headers=auth(a)))
    cid = co.get("checkout_id") or co.get("id")
    ref = co.get("provider_ref") or co.get("ref") or cid
    body = json.dumps({"id": "evt_forged", "kind": "paid", "ref": ref, "checkout_id": cid,
                       "amount_minor": 10_000_000, "currency": "USD"}).encode()
    sig = hmac.new(b"fake-webhook-secret", body, hashlib.sha256).hexdigest()
    client.post("/v1/payments/webhooks/fake", content=body, headers={"x-fake-signature": sig})
    after = ok(client.get("/v1/payments/me/wallet", headers=auth(a)))
    assert (after.get("balance_minor") or 0) <= 100, after
