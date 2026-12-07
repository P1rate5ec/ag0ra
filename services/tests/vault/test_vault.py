from datetime import timedelta

import pytest

from agora.core import events
from agora.core.ids import utcnow
from agora.modules.vault import protocol, service
from agora.modules.vault.models import VaultShare
from tests.conftest import auth


@pytest.fixture
def connected(monkeypatch):
    pairs: set[frozenset] = set()
    from agora.modules.requests import api as requests_api

    monkeypatch.setattr(requests_api, "are_connected", lambda db, a, b: frozenset((a, b)) in pairs)
    return pairs


def _setup(client, make_user):
    owner, friend = make_user(), make_user()
    okey, opub = protocol.generate_keypair()
    fkey, fpub = protocol.generate_keypair()
    assert client.put("/v1/vault/keys/me", json={"public_key": opub}, headers=auth(owner)).status_code == 200
    assert client.put("/v1/vault/keys/me", json={"public_key": fpub}, headers=auth(friend)).status_code == 200
    return owner, friend, okey, fkey, opub, fpub


def test_protocol_roundtrip():
    priv, pub = protocol.generate_keypair()
    body, k = protocol.encrypt_entry(b"my unpublished idea", pub)
    assert protocol.unwrap_key(body["owner_wrapped_key"], priv) == k
    assert protocol.decrypt_entry(body["ciphertext"], body["nonce"], k) == b"my unpublished idea"
    other, _ = protocol.generate_keypair()
    with pytest.raises(Exception):  # noqa: B017
        protocol.unwrap_key(body["owner_wrapped_key"], other)


def test_bad_key_rejected(client, make_user):
    u = make_user()
    assert client.put("/v1/vault/keys/me", json={"public_key": "abc"}, headers=auth(u)).status_code == 422


def test_entry_sealed_and_shared_e2e(client, make_user, connected):
    owner, friend, _okey, fkey, opub, fpub = _setup(client, make_user)
    stranger = make_user()
    body, k = protocol.encrypt_entry(b"secret hypothesis", opub)
    r = client.post("/v1/vault/entries", json=body, headers=auth(owner))
    assert r.status_code == 200, r.text
    entry = r.json()
    assert entry["seal_id"] and entry["timestamp"]["methods"]["local_chain"] == "complete"
    eid = entry["id"]
    # server stores ciphertext only
    full = client.get(f"/v1/vault/entries/{eid}", headers=auth(owner)).json()
    assert "secret" not in full["ciphertext"]
    assert client.get(f"/v1/vault/entries/{eid}", headers=auth(stranger)).status_code == 404
    proof = client.get(f"/v1/vault/entries/{eid}/proof", headers=auth(owner)).json()
    from agora.modules.seal.verify import verify_bundle

    assert verify_bundle(proof, content=b"secret hypothesis")["ok"]

    # key lookup and share require a connection
    assert client.get(f"/v1/vault/keys/{friend.id}", headers=auth(owner)).status_code == 404
    share_req = {"recipient_id": friend.id, "wrapped_key": protocol.wrap_key(k, fpub), "expires_in_hours": 24}
    assert client.post(f"/v1/vault/entries/{eid}/shares", json=share_req, headers=auth(owner)).status_code == 403
    connected.add(frozenset((owner.id, friend.id)))
    assert client.get(f"/v1/vault/keys/{friend.id}", headers=auth(owner)).json()["public_key"] == fpub
    r = client.post(f"/v1/vault/entries/{eid}/shares", json=share_req, headers=auth(owner))
    assert r.status_code == 200, r.text
    sid = r.json()["id"]

    assert [s["id"] for s in client.get("/v1/vault/shared-with-me", headers=auth(friend)).json()] == [sid]
    assert client.get(f"/v1/vault/shares/{sid}/content", headers=auth(stranger)).status_code == 404
    c = client.get(f"/v1/vault/shares/{sid}/content", headers=auth(friend)).json()
    assert c["view_only"] and c["watermark_id"].startswith("wm_")
    k2 = protocol.unwrap_key(c["wrapped_key"], fkey)
    assert protocol.decrypt_entry(c["ciphertext"], c["nonce"], k2) == b"secret hypothesis"

    # revoke
    assert client.post(f"/v1/vault/shares/{sid}/revoke", headers=auth(friend)).status_code == 404
    assert client.post(f"/v1/vault/shares/{sid}/revoke", headers=auth(owner)).json()["state"] == "revoked"
    assert client.get(f"/v1/vault/shares/{sid}/content", headers=auth(friend)).status_code == 410
    log = client.get(f"/v1/vault/entries/{eid}/access-log", headers=auth(owner)).json()
    assert [a["action"] for a in log] == ["view", "denied_revoked"]


def test_share_expires(db, client, make_user, connected):
    owner, friend, _okey, _fkey, opub, fpub = _setup(client, make_user)
    connected.add(frozenset((owner.id, friend.id)))
    body, k = protocol.encrypt_entry(b"x", opub)
    e = service.create_entry(db, owner.id, body["ciphertext"], body["nonce"], body["owner_wrapped_key"], body["sha256"])
    s = service.create_share(db, e, friend.id, protocol.wrap_key(k, fpub), None, 1)
    s.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.get(f"/v1/vault/shares/{s.id}/content", headers=auth(friend)).status_code == 410
    with pytest.raises(ValueError):
        service.create_share(db, e, friend.id, protocol.wrap_key(k, fpub), utcnow() + timedelta(days=365), None)


def test_blocked_cannot_share(db, client, make_user, connected, monkeypatch):
    owner, friend, _okey, _fkey, opub, fpub = _setup(client, make_user)
    connected.add(frozenset((owner.id, friend.id)))
    from agora.modules.moderation import api as mod_api

    monkeypatch.setattr(mod_api, "is_blocked", lambda db, a, b: True)
    body, k = protocol.encrypt_entry(b"x", opub)
    e = service.create_entry(db, owner.id, body["ciphertext"], body["nonce"], body["owner_wrapped_key"], body["sha256"])
    with pytest.raises(PermissionError):
        service.create_share(db, e, friend.id, protocol.wrap_key(k, fpub), None, 1)


def test_export_and_delete(db, client, make_user, connected):
    owner, friend, _okey, _fkey, opub, fpub = _setup(client, make_user)
    connected.add(frozenset((owner.id, friend.id)))
    body, k = protocol.encrypt_entry(b"x", opub)
    e = service.create_entry(db, owner.id, body["ciphertext"], body["nonce"], body["owner_wrapped_key"], body["sha256"])
    service.create_share(db, e, friend.id, protocol.wrap_key(k, fpub), None, 1)
    from agora.modules.vault import api

    ex = api.export_user_data(db, owner.id)
    assert len(ex["entries"]) == 1 and len(ex["shares"]) == 1 and ex["public_key"] == opub
    events.publish(db, "user.deleted", {"user_id": owner.id})
    db.flush()
    assert api.export_user_data(db, owner.id)["entries"] == []
    assert db.query(VaultShare).count() == 0
