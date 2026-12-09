"""Audit H8: a vault key cannot be replaced silently."""
from __future__ import annotations

import time
from datetime import timedelta

import pytest

from agora.core import events
from agora.modules.vault import keys, protocol
from agora.modules.vault.models import VaultKey
from tests.conftest import auth


@pytest.fixture
def connected(monkeypatch):
    pairs: set[frozenset] = set()
    from agora.modules.requests import api as requests_api

    monkeypatch.setattr(requests_api, "are_connected", lambda db, a, b: frozenset((a, b)) in pairs)
    monkeypatch.setattr(requests_api, "connections_of",
                        lambda db, u: [x for p in pairs if u in p for x in p if x != u])
    return pairs


@pytest.fixture
def notes(monkeypatch):
    seen: list[dict] = []
    orig = events.publish

    def spy(db, name, payload):
        if name == "notify":
            seen.append(payload)
        return orig(db, name, payload)

    monkeypatch.setattr(events, "publish", spy)
    return seen


def stale(user) -> dict:
    uid = user if isinstance(user, str) else user.id
    return {"Authorization": f"Bearer dev:{uid}::at={int(time.time()) - 3600}"}


def put(client, user, pub, expected=None, headers=None):
    body = {"public_key": pub} | ({"expected_fingerprint": expected} if expected else {})
    return client.put("/v1/vault/keys/me", json=body, headers=headers or auth(user))


def test_first_key_and_same_key_again(client, make_user):
    u = make_user()
    _, pub = protocol.generate_keypair()
    r = put(client, u, pub)
    assert r.status_code == 200 and r.json()["fingerprint"] == keys.fingerprint(pub) and not r.json()["replaced"]
    # registering the same key again needs nothing (restore, second device) and changes nothing
    assert put(client, u, pub, headers=stale(u)).status_code == 200
    hist = client.get("/v1/vault/keys/me/history", headers=auth(u)).json()
    assert len(hist) == 1 and hist[0]["retired_at"] is None


def test_replace_needs_fingerprint_and_recent_sign_in(client, make_user, connected, notes):
    u, friend, contact_owner = make_user(), make_user(), make_user()
    connected.add(frozenset((u.id, friend.id)))
    _, old = protocol.generate_keypair()
    _, new = protocol.generate_keypair()
    assert put(client, u, old).status_code == 200
    r = put(client, u, new)  # no expected_fingerprint: refused, not silently replaced
    assert r.status_code == 409 and r.json()["detail"]["current_fingerprint"] == keys.fingerprint(old)
    assert put(client, u, new, expected="0" * 64).status_code == 409
    r = put(client, u, new, expected=keys.fingerprint(old), headers=stale(u))  # old session: sign in again
    assert r.status_code == 401 and r.json()["detail"]["code"] == "reauth_required"
    assert client.get(f"/v1/vault/keys/{u.id}", headers=auth(u)).json()["public_key"] == old
    assert not [n for n in notes if n["kind"].endswith("key_changed")]

    r = put(client, u, new, expected=keys.fingerprint(old))
    assert r.status_code == 200 and r.json()["replaced"] and r.json()["recently_changed"]
    kinds = {(n["user_id"], n["kind"]) for n in notes}
    assert (u.id, "security.vault_key_changed") in kinds
    assert (friend.id, "vault.contact_key_changed") in kinds
    assert not any(n["user_id"] == contact_owner.id for n in notes)
    hist = client.get("/v1/vault/keys/me/history", headers=auth(u)).json()
    assert [h["fingerprint"] for h in hist] == [keys.fingerprint(old), keys.fingerprint(new)]
    assert hist[0]["retired_at"] and hist[1]["retired_at"] is None


def test_agent_cannot_replace(client, make_user):
    bot = make_user(is_agent=True)
    _, pub = protocol.generate_keypair()
    assert put(client, bot, pub).status_code == 403


def _pair(client, make_user, connected):
    owner, friend = make_user(), make_user()
    connected.add(frozenset((owner.id, friend.id)))
    _okey, opub = protocol.generate_keypair()
    _, fpub = protocol.generate_keypair()
    put(client, owner, opub)
    put(client, friend, fpub)
    return owner, friend, opub, fpub


def test_fingerprint_safety_number_and_verification(client, make_user, connected):
    owner, friend, _opub, fpub = _pair(client, make_user, connected)
    stranger = make_user()
    r = client.get(f"/v1/vault/keys/{friend.id}/fingerprint", headers=auth(owner)).json()
    assert r["fingerprint"] == keys.fingerprint(fpub) and r["status"] == "unverified"
    assert client.get(f"/v1/vault/keys/{friend.id}/fingerprint", headers=auth(stranger)).status_code == 404
    a = client.get(f"/v1/vault/keys/{friend.id}/safety-number", headers=auth(owner)).json()["safety_number"]
    b = client.get(f"/v1/vault/keys/{owner.id}/safety-number", headers=auth(friend)).json()["safety_number"]
    assert a == b and len(a.split()) == 12 and all(len(g) == 5 and g.isdigit() for g in a.split())
    assert client.post(f"/v1/vault/keys/{friend.id}/verify", json={"fingerprint": "f" * 64},
                       headers=auth(owner)).status_code == 409
    r = client.post(f"/v1/vault/keys/{friend.id}/verify", json={"fingerprint": keys.fingerprint(fpub)},
                    headers=auth(owner))
    assert r.status_code == 200 and r.json()["status"] == "verified"

    _, fnew = protocol.generate_keypair()
    assert put(client, friend, fnew, expected=keys.fingerprint(fpub)).status_code == 200
    r = client.get(f"/v1/vault/keys/{friend.id}/fingerprint", headers=auth(owner)).json()
    assert r["status"] == "changed" and r["verified_fingerprint"] == keys.fingerprint(fpub)
    assert client.delete(f"/v1/vault/keys/{friend.id}/verify", headers=auth(owner)).json() == {"verified": False}


def test_shares_after_key_change(client, make_user, connected, db):
    owner, friend, opub, fpub = _pair(client, make_user, connected)
    body, k = protocol.encrypt_entry(b"idea", opub)
    eid = client.post("/v1/vault/entries", json=body, headers=auth(owner)).json()["id"]
    share = {"recipient_id": friend.id, "wrapped_key": protocol.wrap_key(k, fpub),
             "recipient_fingerprint": keys.fingerprint(fpub)}
    r = client.post(f"/v1/vault/entries/{eid}/shares", json=share, headers=auth(owner))
    assert r.status_code == 200 and r.json()["recipient_fingerprint"] == keys.fingerprint(fpub)
    old_share = r.json()["id"]

    _, fnew = protocol.generate_keypair()
    assert put(client, friend, fnew, expected=keys.fingerprint(fpub)).status_code == 200
    listed = client.get(f"/v1/vault/entries/{eid}/shares", headers=auth(owner)).json()
    assert listed[0]["recipient_key_changed"] is True
    assert client.get(f"/v1/vault/shares/{old_share}/content", headers=auth(friend)).json()["recipient_key_changed"]

    # wrapped to the key the sharer loaded earlier: refused
    assert client.post(f"/v1/vault/entries/{eid}/shares", json=share, headers=auth(owner)).status_code == 409
    fresh = {"recipient_id": friend.id, "wrapped_key": protocol.wrap_key(k, fnew),
             "recipient_fingerprint": keys.fingerprint(fnew)}
    r = client.post(f"/v1/vault/entries/{eid}/shares", json=fresh, headers=auth(owner))
    assert r.status_code == 409 and "recently" in r.json()["detail"]  # cool-down: needs acknowledgement
    r = client.post(f"/v1/vault/entries/{eid}/shares", json=fresh | {"acknowledge_key_change": True},
                    headers=auth(owner))
    assert r.status_code == 200 and r.json()["recipient_key_changed"] is False

    # after the warning window no acknowledgement is needed
    db.expire_all()
    row = db.query(VaultKey).filter_by(user_id=friend.id).one()
    row.changed_at = row.changed_at - keys.KEY_CHANGE_WARNING - timedelta(minutes=1)
    db.commit()  # the client uses its own session (on Postgres)
    assert client.post(f"/v1/vault/entries/{eid}/shares", json=fresh, headers=auth(owner)).status_code == 200


def test_recovery_owner_told_when_contact_changes_key(client, make_user, connected, notes, db):
    from agora.modules.vault.models import VaultRecoveryShare

    owner, friend, _opub, fpub = _pair(client, make_user, connected)
    db.add(VaultRecoveryShare(set_id="set1", owner_id=owner.id, contact_id=friend.id, envelope={"v": 1}))
    db.commit()
    _, fnew = protocol.generate_keypair()
    assert put(client, friend, fnew, expected=keys.fingerprint(fpub)).status_code == 200
    assert (owner.id, "security.vault_recovery_contact_key_changed") in {(n["user_id"], n["kind"]) for n in notes}


def test_reauth_reads_auth_time_from_real_tokens():
    """The vault now uses the shared core check (core/auth.py; its own reauth.py was removed at integration). Same
    reading of real tokens: auth_time, iat only as a fallback, unreadable = not recent; same 5-minute window."""
    from datetime import UTC, datetime

    from agora.core.auth import Principal, _claims_auth_time, is_recent_auth

    def recent(claims: dict) -> bool:
        return is_recent_auth(Principal(user_id="u", roles=set(), is_agent=False, auth_time=_claims_auth_time(claims)))

    now = int(time.time())
    assert recent({"auth_time": now - 60, "iat": 0})
    assert not recent({"auth_time": now - 900})
    assert recent({"iat": now})  # fallback when auth_time is missing
    assert not recent({"auth_time": "garbage"}) and not recent({})
    assert not is_recent_auth(Principal(user_id="u", roles=set(), is_agent=False, auth_time=None))
    assert _claims_auth_time({"auth_time": now}) == datetime.fromtimestamp(now, UTC)


def test_export_and_delete(client, make_user, connected, db):
    from agora.modules.vault import api

    owner, friend, _opub, fpub = _pair(client, make_user, connected)
    client.post(f"/v1/vault/keys/{friend.id}/verify", json={"fingerprint": keys.fingerprint(fpub)}, headers=auth(owner))
    out = api.export_user_data(db, owner.id)
    assert out["key_history"] and out["verified_keys"][0]["user_id"] == friend.id
    assert api.key_fingerprint(db, friend.id) == keys.fingerprint(fpub)
    api.delete_user_data(db, friend.id)
    assert api.export_user_data(db, owner.id)["verified_keys"] == []
