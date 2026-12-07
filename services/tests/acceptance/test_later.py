"""Acceptance criteria for locked later features (VAULT-, SEAL-, IPR-, MP-, COL-, LED-, PR-, WS-, PAY-, ESC-, GOV-)."""
from __future__ import annotations

from tests.acceptance.helpers import ENV, PK, connect, make_group, ok, sha
from tests.conftest import auth


def _entry(client, u, **kw):
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(u))
    body = {"ciphertext": "Y2lwaGVydGV4dA==", "nonce": "bm9uY2U=", "owner_wrapped_key": ENV, "sha256": "a" * 64, **kw}
    return client.post("/v1/vault/entries", json=body, headers=auth(u))


# ---- Idea Vault -----------------------------------------------------------------------------
def test_vault_1_no_plaintext_accepted(client, make_user):
    u = make_user()
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(u))
    r = client.post("/v1/vault/entries", json={"plaintext": "my idea", "sha256": "a" * 64}, headers=auth(u))
    assert r.status_code == 422
    r = client.post("/v1/vault/entries", json={"ciphertext": "Y2lwaGVy", "nonce": "bm9uY2U=", "sha256": "a" * 64,
                                               "owner_wrapped_key": {"key": "rawkey"}}, headers=auth(u))
    assert r.status_code in (400, 422)


def test_vault_2_other_user_cannot_read_entry(client, make_user):
    a, b = make_user(), make_user()
    e = ok(_entry(client, a))
    for path in (f"/v1/vault/entries/{e['id']}", f"/v1/vault/entries/{e['id']}/access-log",
                 f"/v1/vault/entries/{e['id']}/shares"):
        assert client.get(path, headers=auth(b)).status_code in (403, 404), path


def test_vault_3_share_then_revoke(client, make_user):
    a, b = make_user(), make_user()
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(b))
    connect(client, a, b)
    e = ok(_entry(client, a))
    s = ok(client.post(f"/v1/vault/entries/{e['id']}/shares", json={"recipient_id": b.id, "wrapped_key": ENV},
                       headers=auth(a)))
    ok(client.get(f"/v1/vault/shares/{s['id']}/content", headers=auth(b)))
    ok(client.post(f"/v1/vault/shares/{s['id']}/revoke", headers=auth(a)))
    assert client.get(f"/v1/vault/shares/{s['id']}/content", headers=auth(b)).status_code in (403, 404, 410)


def test_vault_4_access_is_logged_for_owner(client, make_user):
    a, b = make_user(), make_user()
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(b))
    connect(client, a, b)
    e = ok(_entry(client, a))
    s = ok(client.post(f"/v1/vault/entries/{e['id']}/shares", json={"recipient_id": b.id, "wrapped_key": ENV},
                       headers=auth(a)))
    client.get(f"/v1/vault/shares/{s['id']}/content", headers=auth(b))
    log = ok(client.get(f"/v1/vault/entries/{e['id']}/access-log", headers=auth(a)))
    assert b.id in str(log)


def test_vault_5_blocked_user_cannot_be_shared_with(client, make_user):
    a, b = make_user(), make_user()
    client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(b))
    connect(client, a, b)
    ok(client.post(f"/v1/moderation/blocks/{a.id}", headers=auth(b)))
    e = ok(_entry(client, a))
    r = client.post(f"/v1/vault/entries/{e['id']}/shares", json={"recipient_id": b.id, "wrapped_key": ENV}, headers=auth(a))
    assert r.status_code in (403, 404), r.text


# ---- Seal ---------------------------------------------------------------------------------
def test_seal_1_hash_seal_verifies(client, make_user):
    a = make_user()
    s = ok(client.post("/v1/seal/hash", json={"sha256": sha("idea")}, headers=auth(a)))
    good = ok(client.post(f"/v1/seal/{s['seal_id']}/verify", json={"sha256": sha("idea")}, headers=auth(a)))
    bad = ok(client.post(f"/v1/seal/{s['seal_id']}/verify", json={"sha256": sha("other")}, headers=auth(a)))
    assert str(good).count("True") > str(bad).count("True"), (good, bad)


def test_seal_2_other_user_cannot_read_seal_or_payload(client, make_user):
    a, b = make_user(), make_user()
    s = ok(client.post("/v1/seal/hash", json={"sha256": sha("idea"), "meta": {"title": "Secret"}}, headers=auth(a)))
    assert client.get(f"/v1/seal/{s['seal_id']}", headers=auth(b)).status_code in (403, 404)
    assert client.get(f"/v1/seal/{s['seal_id']}/payload", headers=auth(b)).status_code in (403, 404)


def test_seal_3_mine_lists_only_own(client, make_user):
    a, b = make_user(), make_user()
    s = ok(client.post("/v1/seal/hash", json={"sha256": sha("idea")}, headers=auth(a)))
    assert s["seal_id"] not in str(ok(client.get("/v1/seal/mine", headers=auth(b))))


# ---- IP registry ---------------------------------------------------------------------------
def _record(client, u, **kw):
    body = {"kind": "idea", "title": "Secret idea", "sha256": sha("r"), "license": "CC-BY-4.0", **kw}
    return ok(client.post("/v1/ipregistry/records", json=body, headers=auth(u)))


def test_ipr_1_private_by_default(client, make_user):
    a, b = make_user(), make_user()
    r = _record(client, a)
    assert client.get(f"/v1/ipregistry/records/{r['id']}", headers=auth(b)).status_code in (403, 404)
    assert r["id"] not in str(ok(client.get("/v1/ipregistry/public", headers=auth(b))))


def test_ipr_2_says_not_a_patent(client, make_user):
    a = make_user()
    r = _record(client, a)
    text = str(r) + client.get(f"/v1/ipregistry/records/{r['id']}/export", headers=auth(a)).text
    assert "not a patent" in text.lower(), text[:300]


def test_ipr_3_export_owner_only(client, make_user):
    a, b = make_user(), make_user()
    r = _record(client, a)
    assert client.get(f"/v1/ipregistry/records/{r['id']}/export", headers=auth(b)).status_code in (403, 404)


def test_ipr_4_public_visible_after_switch(client, make_user):
    a, b = make_user(), make_user()
    r = _record(client, a)
    ok(client.patch(f"/v1/ipregistry/records/{r['id']}/visibility", json={"visibility": "public"}, headers=auth(a)))
    assert r["id"] in str(ok(client.get("/v1/ipregistry/public", headers=auth(b))))
    assert client.patch(f"/v1/ipregistry/records/{r['id']}/visibility", json={"visibility": "private"},
                        headers=auth(b)).status_code in (403, 404)


# ---- Missing Piece ------------------------------------------------------------------------
def test_mp_1_request_detail_not_for_strangers(client, make_user):
    a, b = make_user(), make_user()
    r = ok(client.post("/v1/missingpiece/requests", json={"title": "Need stats help"}, headers=auth(a)))
    assert client.get(f"/v1/missingpiece/requests/{r['id']}/helpers", headers=auth(b)).status_code in (403, 404)
    assert client.post(f"/v1/missingpiece/requests/{r['id']}/close", json={}, headers=auth(b)).status_code in (403, 404, 422)


def test_mp_2_blocked_user_hidden_from_board(client, make_user):
    a, b = make_user(), make_user()
    ok(client.post("/v1/missingpiece/requests", json={"title": "Open call zq7", "visibility": "board"}, headers=auth(a)))
    ok(client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a)))
    assert "zq7" not in client.get("/v1/missingpiece/board", headers=auth(b)).text
    assert "zq7" not in client.get("/v1/missingpiece/inbox", headers=auth(b)).text


def test_mp_3_agent_cannot_invite(client, make_user):
    a = make_user()
    bot = make_user("AI", is_agent=True)
    r = client.post("/v1/missingpiece/requests", json={"title": "x"}, headers=auth(bot))
    if r.status_code in (200, 201):
        inv = client.post(f"/v1/missingpiece/requests/{r.json()['id']}/helpers/{a.id}/invite", json={},
                          headers=auth(bot))
        assert inv.status_code in (403, 422), inv.text


# ---- Collision of the Week ----------------------------------------------------------------
def test_col_1_opt_in_required(client, make_user):
    a = make_user()
    body = ok(client.get("/v1/matching/collision/current", headers=auth(a)))
    assert body["opted_in"] is False and body["collision"] is None


def test_col_2_opt_in_and_out(client, make_user):
    a = make_user()
    ok(client.post("/v1/matching/collision/opt-in", headers=auth(a)))
    assert ok(client.get("/v1/matching/collision/current", headers=auth(a)))["opted_in"] is True
    ok(client.post("/v1/matching/collision/opt-out", headers=auth(a)))
    assert ok(client.get("/v1/matching/collision/current", headers=auth(a)))["opted_in"] is False


# ---- Contribution ledger ------------------------------------------------------------------
def test_led_1_non_member_cannot_read_or_write(client, make_user):
    a, b = make_user(), make_user()
    g = make_group(client, a)
    assert client.get(f"/v1/ledger/groups/{g['id']}/contributions", headers=auth(b)).status_code in (403, 404)
    assert client.post("/v1/ledger/contributions", json={"group_id": g["id"], "subject_id": "p", "kind": "analysis"},
                       headers=auth(b)).status_code in (403, 404)


def test_led_2_entries_never_edited(client, make_user):
    a = make_user()
    g = make_group(client, a)
    c = ok(client.post("/v1/ledger/contributions", json={"group_id": g["id"], "subject_id": "p", "kind": "analysis",
                                                         "description": "v1"}, headers=auth(a)))
    paths = client.app.openapi()["paths"]
    for p, ops in paths.items():
        if p.startswith("/v1/ledger/contributions/{"):
            assert not ({"put", "patch", "delete"} & set(ops)), p
    ok(client.post("/v1/ledger/contributions", json={"group_id": g["id"], "subject_id": "p", "kind": "analysis",
                                                     "description": "v2", "corrects_id": c["id"]}, headers=auth(a)))
    assert "v1" in client.get(f"/v1/ledger/groups/{g['id']}/contributions", headers=auth(a)).text


def test_led_3_agent_cannot_sign_agreement(client, make_user):
    a = make_user()
    bot = make_user("AI", is_agent=True)
    g = make_group(client, a)
    ag = ok(client.post("/v1/ledger/agreements", json={"group_id": g["id"]}, headers=auth(a)))
    assert client.post(f"/v1/ledger/agreements/{ag['id']}/sign", json={}, headers=auth(bot)).status_code in (403, 422)


# ---- Paper Rooms --------------------------------------------------------------------------
def test_pr_1_room_creates_group(client, make_user):
    a = make_user()
    r = ok(client.post("/v1/paperrooms", json={"identifier": "10.1000/xyz"}, headers=auth(a)))
    assert r.get("group_id") and ok(client.get(f"/v1/paperrooms/{r['id']}", headers=auth(a)))


def test_pr_2_private_room_not_for_strangers(client, make_user):
    a, b = make_user(), make_user()
    r = ok(client.post("/v1/paperrooms", json={"identifier": "10.1000/xyz", "audience": "mine"}, headers=auth(a)))
    assert client.get(f"/v1/paperrooms/{r['id']}", headers=auth(b)).status_code in (403, 404)
    assert client.post(f"/v1/paperrooms/{r['id']}/regenerate", headers=auth(b)).status_code in (403, 404)


def test_pr_3_group_map_members_only(client, make_user):
    a, b = make_user(), make_user()
    g = make_group(client, a)
    assert client.get(f"/v1/paperrooms/maps/{g['id']}", headers=auth(b)).status_code in (403, 404)
