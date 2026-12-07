"""Vault key recovery: recovery-key backup, trusted contacts (Shamir) and recovery requests with a waiting period."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from agora.core.ids import utcnow
from agora.modules.vault import protocol, recovery
from agora.modules.vault import recovery_protocol as rp
from tests.conftest import auth


@pytest.fixture
def env(monkeypatch):
    """Connections, blocks, notifications and a movable clock."""
    from agora.modules.moderation import api as mod_api
    from agora.modules.requests import api as requests_api

    state: dict = {"pairs": set(), "blocked": set(), "notes": [], "shift": timedelta(0)}
    monkeypatch.setattr(requests_api, "are_connected", lambda db, a, b: frozenset((a, b)) in state["pairs"])
    monkeypatch.setattr(mod_api, "is_blocked", lambda db, a, b: frozenset((a, b)) in state["blocked"])
    monkeypatch.setattr(recovery, "notify", lambda db, uid, kind, title, body="", data=None:
                        state["notes"].append((uid, kind, data or {})))
    monkeypatch.setattr(recovery, "utcnow", lambda: utcnow() + state["shift"])
    return state


def _member(client, make_user, **kw):
    u = make_user(**kw)
    priv, pub = protocol.generate_keypair()
    assert client.put("/v1/vault/keys/me", json={"public_key": pub}, headers=auth(u)).status_code == 200
    return u, priv, pub


def _setup(client, make_user, env, n=3, t=2):
    owner, _opriv, opub = _member(client, make_user)
    contacts = [_member(client, make_user) for _ in range(n)]
    for c, _, _ in contacts:
        env["pairs"].add(frozenset((owner.id, c.id)))
    key = os.urandom(32)
    bundle = {"v": 1, "vault": {"public_key": opub, "private_key": "secret-private-key-b64"}}
    body = rp.encrypt_backup(key, owner.id, bundle)
    assert client.put("/v1/vault/keys/me/backup", json=body, headers=auth(owner)).status_code == 200
    check = body["key_check"]
    shares = rp.split(key, n, t)
    payload = {"threshold": t, "shares": [
        {"contact_id": c.id, "envelope": protocol.wrap_key(rp.share_payload(s, owner.id, t, check), cpub)}
        for (c, _, cpub), s in zip(contacts, shares, strict=True)]}
    return owner, contacts, key, bundle, payload


def test_recovery_key_text_roundtrip_and_typos():
    key = bytes(range(32))
    text = rp.format_recovery_key(key)
    assert len(text.split("-")) == 14 and all(len(g) == 4 for g in text.split("-"))
    assert rp.parse_recovery_key(text.lower().replace("-", " ")) == key
    bad = ("1" if text[0] != "1" else "2") + text[1:]
    with pytest.raises(ValueError):
        rp.parse_recovery_key(bad)


def test_shamir_known_vectors_and_thresholds():
    assert rp.gf_mul(0x57, 0x83) == 0xC1 and rp.gf_mul(0x57, 0x13) == 0xFE  # FIPS-197 examples
    assert all(rp.gf_mul(a, rp.gf_inv(a)) == 1 for a in range(1, 256))
    # deterministic coefficients: f(x) = 0x2A + 0x07 x  ->  f(1)=0x2D, f(2)=0x24, f(3)=0x23
    shares = rp.split(b"\x2a", 3, 2, rand=lambda n: b"\x07" * n)
    assert shares == [b"\x01\x2d", b"\x02\x24", b"\x03\x23"]
    secret = os.urandom(32)
    sh = rp.split(secret, 5, 3)
    assert rp.combine(sh[:3]) == secret and rp.combine([sh[4], sh[1], sh[2]]) == secret
    assert rp.combine(sh[:2]) != secret  # below threshold
    with pytest.raises(ValueError):
        rp.split(secret, 3, 1)


def test_backup_routes_store_only_ciphertext(client, make_user, env):
    owner, _, _, _bundle, _ = _setup(client, make_user, env)
    got = client.get("/v1/vault/keys/me/backup", headers=auth(owner)).json()
    assert set(got) == {"version", "ciphertext", "nonce", "key_check", "created_at", "updated_at"}
    assert "secret-private-key" not in json.dumps(got)
    other = make_user()
    assert client.get("/v1/vault/keys/me/backup", headers=auth(other)).status_code == 404
    with pytest.raises(ValueError):
        rp.decrypt_backup(os.urandom(32), owner.id, got)
    assert client.delete("/v1/vault/keys/me/backup", headers=auth(owner)).json() == {"deleted": True}
    assert client.get("/v1/vault/keys/me/backup", headers=auth(owner)).status_code == 404


def test_agent_refused(client, make_user, env):
    bot = make_user(is_agent=True)
    body = rp.encrypt_backup(os.urandom(32), bot.id, {"v": 1})
    assert client.put("/v1/vault/keys/me/backup", json=body, headers=auth(bot)).status_code == 403
    assert client.get("/v1/vault/recovery/held", headers=auth(bot)).status_code == 403
    assert client.post("/v1/vault/recovery/requests", json={"temp_public_key": protocol.generate_keypair()[1]},
                       headers=auth(bot)).status_code == 403


def test_contacts_validation_blocked_and_unconnected(client, make_user, env):
    owner, contacts, _, _, payload = _setup(client, make_user, env)
    bad_t = {**payload, "threshold": 4}
    assert client.put("/v1/vault/recovery/contacts", json=bad_t, headers=auth(owner)).status_code == 422
    two = {"threshold": 2, "shares": payload["shares"][:2]}
    assert client.put("/v1/vault/recovery/contacts", json=two, headers=auth(owner)).status_code == 422
    env["blocked"].add(frozenset((owner.id, contacts[0][0].id)))
    assert client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner)).status_code == 403
    env["blocked"].clear()
    env["pairs"].discard(frozenset((owner.id, contacts[1][0].id)))
    assert client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner)).status_code == 403
    env["pairs"].add(frozenset((owner.id, contacts[1][0].id)))
    r = client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner))
    assert r.status_code == 200, r.text
    assert r.json()["threshold"] == 2 and len(r.json()["contacts"]) == 3 and r.json()["matches_backup"]
    held = client.get("/v1/vault/recovery/held", headers=auth(contacts[0][0])).json()
    assert held == [{"owner_id": owner.id, "display_name": owner.display_name, "threshold": 2,
                     "since": held[0]["since"]}]
    # a new recovery key invalidates the old shares
    client.put("/v1/vault/keys/me/backup", json=rp.encrypt_backup(os.urandom(32), owner.id, {"v": 1}),
               headers=auth(owner))
    assert client.get("/v1/vault/recovery/contacts", headers=auth(owner)).json()["contacts"] == []


def _approve(client, contact, cpriv, req, owner_id, temp_pub):
    inc = client.get("/v1/vault/recovery/requests/incoming", headers=auth(contact)).json()
    item = next(x for x in inc if x["id"] == req)
    raw = protocol.unwrap_key(item["my_envelope"], cpriv)
    _, meta = rp.read_share_payload(raw)
    assert meta["owner_id"] == owner_id  # contact checks the share belongs to the requester
    assert item["temp_public_key"] == temp_pub  # and compares rp.safety_code(temp_pub) out of band
    env = protocol.wrap_key(raw, item["temp_public_key"])
    return client.post(f"/v1/vault/recovery/requests/{req}/approve", json={"envelope": env}, headers=auth(contact))


def test_full_social_recovery_with_waiting_period(client, make_user, env):
    owner, contacts, key, bundle, payload = _setup(client, make_user, env)
    assert client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner)).status_code == 200
    tpriv, tpub = protocol.generate_keypair()
    r = client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub}, headers=auth(owner))
    assert r.status_code == 200, r.text
    req = r.json()["id"]
    kinds = {(uid, k) for uid, k, _ in env["notes"]}
    assert (owner.id, "security.vault_recovery_started") in kinds
    assert all((c.id, "vault.recovery_request") in kinds for c, _, _ in contacts)
    # one open request at a time
    assert client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub},
                       headers=auth(owner)).status_code == 409

    (c1, p1, _), (c2, p2, _), (c3, _, _) = contacts
    assert _approve(client, c1, p1, req, owner.id, tpub).status_code == 200
    assert _approve_status_after_close(client, c1, req, tpub) == 409  # already answered
    assert client.post(f"/v1/vault/recovery/requests/{req}/decline", headers=auth(c1)).status_code == 409
    assert client.post(f"/v1/vault/recovery/requests/{req}/decline", headers=auth(c3)).status_code == 200
    assert _approve(client, c2, p2, req, owner.id, tpub).status_code == 200
    outsider = make_user()
    assert client.post(f"/v1/vault/recovery/requests/{req}/decline", headers=auth(outsider)).status_code == 404

    mine = client.get("/v1/vault/recovery/requests/mine", headers=auth(owner)).json()
    assert mine["approvals"] == 2 and not mine["released"] and mine["shares"] == []
    assert client.get(f"/v1/vault/recovery/requests/{req}", headers=auth(c1)).status_code == 404

    env["shift"] = timedelta(hours=24, minutes=1)
    mine = client.get(f"/v1/vault/recovery/requests/{req}", headers=auth(owner)).json()
    assert mine["released"] and len(mine["shares"]) == 2
    shares = [rp.read_share_payload(protocol.unwrap_key(e, tpriv))[0] for e in mine["shares"]]
    recovered = rp.combine(shares)
    assert recovered == key
    backup = client.get("/v1/vault/keys/me/backup", headers=auth(owner)).json()
    assert rp.decrypt_backup(recovered, owner.id, backup) == bundle
    assert client.post(f"/v1/vault/recovery/requests/{req}/complete", headers=auth(owner)).json()["status"] == "completed"


def test_cancel_and_blocked_contact_cannot_approve(client, make_user, env):
    owner, contacts, _, _, payload = _setup(client, make_user, env)
    client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner))
    tpub = protocol.generate_keypair()[1]
    req = client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub}, headers=auth(owner)).json()["id"]
    c1, _p1, _ = contacts[0]
    env["blocked"].add(frozenset((owner.id, c1.id)))
    assert client.get("/v1/vault/recovery/requests/incoming", headers=auth(c1)).json() == []
    assert client.post(f"/v1/vault/recovery/requests/{req}/approve", json={"envelope": protocol.wrap_key(b"x", tpub)},
                       headers=auth(c1)).status_code == 403
    env["blocked"].clear()
    assert client.post(f"/v1/vault/recovery/requests/{req}/cancel", headers=auth(owner)).json()["status"] == "cancelled"
    assert any(k == "vault.recovery_cancelled" for _, k, _ in env["notes"])
    assert _approve_status_after_close(client, c1, req, tpub) == 409
    # contacts cannot be changed while a request is open; after cancel they can
    assert client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner)).status_code == 200


def _approve_status_after_close(client, contact, req, tpub):
    return client.post(f"/v1/vault/recovery/requests/{req}/approve", json={"envelope": protocol.wrap_key(b"x", tpub)},
                       headers=auth(contact)).status_code


def test_expiry_and_weekly_limit(client, make_user, env):
    owner, contacts, _, _, payload = _setup(client, make_user, env)
    client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner))
    tpub = protocol.generate_keypair()[1]
    req = client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub}, headers=auth(owner)).json()["id"]
    env["shift"] = timedelta(days=7, minutes=1)
    got = client.get(f"/v1/vault/recovery/requests/{req}", headers=auth(owner)).json()
    assert got["status"] == "expired" and got["shares"] == []
    assert client.get("/v1/vault/recovery/requests/incoming", headers=auth(contacts[0][0])).json() == []
    assert _approve_status_after_close(client, contacts[0][0], req, tpub) == 409
    # three requests in a week, then 429
    for _ in range(3):
        r = client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub}, headers=auth(owner))
        if r.status_code == 429:
            break
        assert r.status_code == 200
        client.post(f"/v1/vault/recovery/requests/{r.json()['id']}/cancel", headers=auth(owner))
    assert client.post("/v1/vault/recovery/requests", json={"temp_public_key": tpub},
                       headers=auth(owner)).status_code == 429


def test_request_needs_contacts_and_valid_key(client, make_user, env):
    owner, _, _ = _member(client, make_user)
    assert client.post("/v1/vault/recovery/requests", json={"temp_public_key": protocol.generate_keypair()[1]},
                       headers=auth(owner)).status_code == 409
    owner2, _, _, _, payload = _setup(client, make_user, env)
    client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner2))
    assert client.post("/v1/vault/recovery/requests", json={"temp_public_key": "abc"},
                       headers=auth(owner2)).status_code == 422


def test_user_deleted_cleans_up(db, client, make_user, env):
    from agora.modules.vault import api

    owner, contacts, _, _, payload = _setup(client, make_user, env)
    client.put("/v1/vault/recovery/contacts", json=payload, headers=auth(owner))
    assert api.has_recovery_backup(db, owner.id)
    assert api.export_user_data(db, owner.id)["recovery"]["trusted_contacts"]["threshold"] == 2
    api.delete_user_data(db, contacts[0][0].id)
    assert any(k == "security.vault_recovery_contact_left" for _, k, _ in env["notes"])
    api.delete_user_data(db, owner.id)
    assert not api.has_recovery_backup(db, owner.id)


def test_safety_code_format():
    code = rp.safety_code(protocol.generate_keypair()[1])
    assert len(code) == 9 and code[4] == " " and code.replace(" ", "").isdigit()
