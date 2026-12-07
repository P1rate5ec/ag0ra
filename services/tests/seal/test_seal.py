import base64
import hashlib

import pytest

from agora.core import events
from agora.modules.seal import api, timestamping
from agora.modules.seal.models import ChainEntry
from tests.conftest import auth


def test_seal_payload_and_verify(db, make_user):
    u = make_user()
    s = api.seal_payload(db, u.id, b"hello idea", "test")
    assert s["sha256"] == hashlib.sha256(b"hello idea").hexdigest()
    assert s["timestamp"]["methods"]["local_chain"] == "complete"
    assert api.verify_payload(db, s["seal_id"], b"hello idea")
    assert not api.verify_payload(db, s["seal_id"], b"other")
    assert api.get_seal(db, s["seal_id"])["seal_id"] == s["seal_id"]
    assert api.get_seal(db, "nope") is None
    assert api.release_payload(db, s["seal_id"]) is None  # nothing stored, no policy


def test_hash_only_rejects_bad_hash(db, make_user):
    u = make_user()
    with pytest.raises(ValueError):
        api.seal_hash(db, u.id, "xyz", "test")


def test_chain_links_and_detects_tamper(db, make_user):
    u = make_user()
    for i in range(3):
        api.seal_payload(db, u.id, f"p{i}".encode(), "t")
    r = api.verify_chain(db)
    assert r["ok"] and r["length"] == 3
    e = db.get(ChainEntry, 2)
    e.sha256 = "0" * 64
    db.flush()
    r = api.verify_chain(db)
    assert not r["ok"] and r["broken_at"] == 2


def test_ciphertext_and_k_of_n_release(db, make_user):
    o, a, b, c = make_user(), make_user(), make_user(), make_user()
    pol = {"type": "k_of_n", "approvers": [a.id, b.id, c.id], "k": 2}
    s = api.seal_payload(db, o.id, b"secret result", "result", store_ciphertext=True, release_policy=pol)
    assert s["has_ciphertext"]
    assert api.owner_payload(db, s["seal_id"], o.id) == b"secret result"
    assert api.owner_payload(db, s["seal_id"], a.id) is None
    api.approve_release(db, s["seal_id"], a.id)
    assert not api.is_released(db, s["seal_id"])
    assert api.release_payload(db, s["seal_id"]) is None
    with pytest.raises(PermissionError):
        api.approve_release(db, s["seal_id"], o.id)
    api.approve_release(db, s["seal_id"], b.id)
    assert api.is_released(db, s["seal_id"])
    assert api.release_payload(db, s["seal_id"]) == b"secret result"


def test_all_of_with_not_before(db, make_user):
    o, a = make_user(), make_user()
    pol = {"type": "all_of", "approvers": [a.id], "not_before": "2999-01-01T00:00:00+00:00"}
    s = api.seal_hash(db, o.id, "a" * 64, "t", release_policy=pol)
    api.approve_release(db, s["seal_id"], a.id)
    assert not api.is_released(db, s["seal_id"])


def test_proof_bundle_verifies_offline(db, make_user):
    u = make_user()
    s = api.seal_payload(db, u.id, b"data", "t")
    bundle = api.proof_bundle(db, s["seal_id"])
    assert "not a patent" in bundle["statement"]
    assert api.verify_bundle(bundle, content=b"data")["ok"]
    assert not api.verify_bundle(bundle, content=b"data2")["ok"]
    bundle["proofs"][0]["data"]["at"] = "2000-01-01T00:00:00+00:00"
    assert not api.verify_bundle(bundle, content=b"data")["ok"]


def test_external_timestampers_with_fake_transport(db, make_user, monkeypatch):
    calls = []

    def fake(method, url, body, headers):
        calls.append((method, url))
        if "tsa" in url:
            return b"\x30\x03" + body  # fake TSR that contains the request (and so the hash)
        if url.endswith("/digest"):
            return b"pending"
        raise RuntimeError("not yet")

    monkeypatch.setenv("AGORA_SEAL_TSA_URL", "https://tsa.example/tsr")
    monkeypatch.setenv("AGORA_SEAL_OTS_CALENDARS", "https://cal.example")
    timestamping.set_transport(fake)
    try:
        u = make_user()
        s = api.seal_payload(db, u.id, b"x", "t")
        m = s["timestamp"]["methods"]
        assert m["rfc3161"] == "complete" and m["opentimestamps"] == "pending"
        bundle = api.proof_bundle(db, s["seal_id"])
        assert api.verify_bundle(bundle, content=b"x")["ok"]
        assert api.upgrade_pending_proofs(db) == 0
        timestamping.set_transport(lambda *a: b"done")
        assert api.upgrade_pending_proofs(db) == 1
        assert api.get_seal(db, s["seal_id"])["timestamp"]["methods"]["opentimestamps"] == "complete"
    finally:
        timestamping.set_transport(None)
    tsq = timestamping.build_tsq("ab" * 32, 5)
    assert bytes.fromhex("ab" * 32) in tsq and tsq[0] == 0x30
    assert base64.b64encode(tsq)


def test_routes_and_idor(client, db, make_user):
    o, a, x = make_user(), make_user(), make_user()
    r = client.post("/v1/seal/hash", json={"sha256": "b" * 64, "kind": "idea",
                                           "release_policy": {"type": "all_of", "approvers": [a.id]}},
                    headers=auth(o))
    assert r.status_code == 200, r.text
    sid = r.json()["seal_id"]
    assert [s["seal_id"] for s in client.get("/v1/seal/mine", headers=auth(o)).json()] == [sid]
    assert client.get(f"/v1/seal/{sid}", headers=auth(x)).status_code == 404
    assert client.get(f"/v1/seal/{sid}/proof", headers=auth(x)).status_code == 404
    bundle = client.get(f"/v1/seal/{sid}/proof", headers=auth(o)).json()
    v = client.post("/v1/seal/verify-bundle", json={"bundle": bundle, "sha256": "b" * 64}, headers=auth(x)).json()
    assert v["ok"]
    assert client.post(f"/v1/seal/{sid}/approve", headers=auth(o)).status_code == 403
    r = client.post(f"/v1/seal/{sid}/approve", headers=auth(a))
    assert r.status_code == 200 and r.json()["released"]
    assert client.post(f"/v1/seal/{sid}/verify", json={"sha256": "b" * 64}, headers=auth(o)).json()["matches"]


def test_export_and_user_deleted(db, make_user):
    u = make_user()
    s = api.seal_payload(db, u.id, b"z", "t", meta={"title": "x"}, store_ciphertext=True)
    assert len(api.export_user_data(db, u.id)["seals"]) == 1
    events.publish(db, "user.deleted", {"user_id": u.id})
    g = api.get_seal(db, s["seal_id"])
    assert g["owner_id"] == "deleted" and not g["has_ciphertext"] and g["meta"] == {}
    assert api.verify_chain(db)["ok"]


def test_payload_route_respects_release(client, db, make_user):
    o, a, b = make_user(), make_user(), make_user()
    s = api.seal_payload(db, o.id, b"sealed analysis", "analysis", store_ciphertext=True,
                         release_policy={"type": "all_of", "approvers": [a.id, b.id]})
    db.commit()
    sid = s["seal_id"]
    assert base64.b64decode(client.get(f"/v1/seal/{sid}/payload", headers=auth(o)).json()["payload_b64"]) == b"sealed analysis"
    assert client.get(f"/v1/seal/{sid}/payload", headers=auth(a)).status_code == 403
    client.post(f"/v1/seal/{sid}/approve", headers=auth(a))
    client.post(f"/v1/seal/{sid}/approve", headers=auth(b))
    r = client.get(f"/v1/seal/{sid}/payload", headers=auth(a))
    assert r.status_code == 200 and base64.b64decode(r.json()["payload_b64"]) == b"sealed analysis"
