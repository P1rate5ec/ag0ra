"""Wave-3 integration: Idea Vault entry -> seal (timestamp proof) -> ipregistry record and Title with a trail.
Checks who can and cannot see each piece, and that the vault ciphertext never leaves the vault.
Real modules through the HTTP API; the Title routes are switched on the way their module tests do it."""
from __future__ import annotations

import base64
import hashlib
import json

import pytest

from tests.conftest import auth

PK = base64.b64encode(b"k" * 32).decode()
ENV = {"v": 1, "epk": PK, "nonce": "bm9uY2U=", "ct": "Y3Q="}
CIPHERTEXT = base64.b64encode(b"encrypted idea: a new assay").decode()
H = hashlib.sha256(b"a new assay").hexdigest()


@pytest.fixture
def titles_on(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")


def _entry(client, owner) -> dict:
    assert client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(owner)).status_code == 200
    r = client.post("/v1/vault/entries", headers=auth(owner),
                    json={"ciphertext": CIPHERTEXT, "nonce": "bm9uY2U=", "owner_wrapped_key": ENV, "sha256": H})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_vault_entry_is_sealed_and_proof_is_checkable(client, make_user):
    a, b = make_user("Ada"), make_user("Bo")
    entry = _entry(client, a)
    sid = entry["seal_id"]
    assert sid and entry["sha256"] == H
    # the owner holds a proof; nobody else can read the entry, its proof or its seal
    proof = client.get(f"/v1/vault/entries/{entry['id']}/proof", headers=auth(a))
    assert proof.status_code == 200, proof.text
    for path in (f"/v1/vault/entries/{entry['id']}", f"/v1/vault/entries/{entry['id']}/proof", f"/v1/seal/{sid}",
                 f"/v1/seal/{sid}/proof", f"/v1/seal/{sid}/payload"):
        assert client.get(path, headers=auth(b)).status_code in (403, 404), path
    assert client.get("/v1/vault/entries", headers=auth(b)).json() == []
    assert sid in str(client.get("/v1/seal/mine", headers=auth(a)).json())
    # the seal matches the entry's hash and nothing else; the bundle verifies statelessly
    assert client.post(f"/v1/seal/{sid}/verify", json={"sha256": H}, headers=auth(a)).json()["matches"] is True
    assert client.post(f"/v1/seal/{sid}/verify", json={"sha256": "0" * 64}, headers=auth(a)).json()["matches"] is False
    good = client.post("/v1/seal/verify-bundle", json={"bundle": proof.json(), "sha256": H}, headers=auth(b))
    bad = client.post("/v1/seal/verify-bundle", json={"bundle": proof.json(), "sha256": "0" * 64}, headers=auth(b))
    assert good.status_code == 200 and bad.status_code == 200, (good.text, bad.text)
    assert good.json() != bad.json()
    assert CIPHERTEXT not in json.dumps(proof.json())  # a proof carries the hash, never the content


def test_registered_record_visibility_follows_owner_contributor_public(client, make_user):
    a, b, c = make_user("Ada"), make_user("Bo"), make_user("Cy")
    entry = _entry(client, a)
    r = client.post("/v1/ipregistry/records", headers=auth(a),
                    json={"kind": "idea", "title": "A new assay", "sha256": H, "license": "CC-BY-4.0",
                          "contributors": [{"user_id": c.id, "name": "Cy", "roles": ["methodology"]}]})
    assert r.status_code in (200, 201), r.text
    rec = r.json()
    rid = rec["id"]
    assert rec["visibility"] == "private"
    for who, code in ((a, 200), (c, 200), (b, 404)):
        assert client.get(f"/v1/ipregistry/records/{rid}", headers=auth(who)).status_code == code, who.display_name
        assert client.get(f"/v1/ipregistry/records/{rid}/export", headers=auth(who)).status_code == code
    assert rid not in str(client.get("/v1/ipregistry/public", headers=auth(b)).json())
    # the export's proof is for the same hash the vault sealed
    export = client.get(f"/v1/ipregistry/records/{rid}/export", headers=auth(c)).json()
    check = client.post("/v1/seal/verify-bundle", json={"bundle": export["proof"], "sha256": H}, headers=auth(c))
    vault_proof = client.get(f"/v1/vault/entries/{entry['id']}/proof", headers=auth(a)).json()
    vault_check = client.post("/v1/seal/verify-bundle", json={"bundle": vault_proof, "sha256": H}, headers=auth(a))
    assert check.status_code == 200 and check.json()["ok"] is True and vault_check.json()["ok"] is True
    assert export["proof"] != vault_proof  # two separate seals of the same hash
    assert CIPHERTEXT not in json.dumps(export)
    # a listed contributor still cannot open the vault entry itself, and cannot change visibility
    assert client.get(f"/v1/vault/entries/{entry['id']}", headers=auth(c)).status_code in (403, 404)
    assert client.patch(f"/v1/ipregistry/records/{rid}/visibility", json={"visibility": "public"},
                        headers=auth(c)).status_code in (403, 404)
    assert client.patch(f"/v1/ipregistry/records/{rid}/visibility", json={"visibility": "public"},
                        headers=auth(a)).status_code == 200
    assert client.get(f"/v1/ipregistry/records/{rid}", headers=auth(b)).status_code == 200
    assert rid in str(client.get("/v1/ipregistry/public", headers=auth(b)).json())
    assert client.get(f"/v1/vault/entries/{entry['id']}", headers=auth(b)).status_code in (403, 404)  # still private


def test_title_from_vault_entry_cosign_and_trail(client, make_user, titles_on):
    a, b, c = make_user("Ada"), make_user("Bo"), make_user("Cy")
    entry = _entry(client, a)
    r = client.post("/v1/ipregistry/titles", headers=auth(a),
                    json={"item_kind": "analysis", "title": "Assay analysis", "sha256": H, "contributor_ids": [c.id],
                          "ownership_basis": "I wrote it", "vault_entry_ids": [entry["id"]]})
    assert r.status_code in (200, 201), r.text
    title = r.json()
    tid = title["id"]
    assert title["status"] == "asserted"
    assert client.get(f"/v1/ipregistry/titles/{tid}", headers=auth(b)).status_code == 404
    assert client.get(f"/v1/ipregistry/items/{tid}/trail", headers=auth(b)).status_code == 404
    assert client.post(f"/v1/ipregistry/titles/{tid}/cosign", headers=auth(b)).status_code in (403, 404)
    assert client.post(f"/v1/ipregistry/titles/{tid}/terms", json={"licence_key": "MIT"}, headers=auth(c)).status_code == 403
    r = client.post(f"/v1/ipregistry/titles/{tid}/cosign", headers=auth(c))
    assert r.status_code == 200, r.text
    assert client.get(f"/v1/ipregistry/titles/{tid}", headers=auth(a)).json()["status"] == "confirmed"
    assert client.post(f"/v1/ipregistry/titles/{tid}/terms", json={"licence_key": "MIT"}, headers=auth(a)).status_code == 200

    trail = client.get(f"/v1/ipregistry/items/{tid}/trail", headers=auth(c))
    assert trail.status_code == 200, trail.text
    text = json.dumps(trail.json())
    assert entry["seal_id"] in text or entry["id"] in text  # the vault timestamp is on the trail...
    assert CIPHERTEXT not in text and "owner_wrapped_key" not in text  # ...its content never is
    export = client.get(f"/v1/ipregistry/items/{tid}/trail/export", headers=auth(a))
    assert export.status_code == 200 and CIPHERTEXT not in export.text
    assert client.get(f"/v1/ipregistry/items/{tid}/trail/export", headers=auth(b)).status_code == 404


def test_title_cannot_borrow_someone_elses_vault_timestamp(client, make_user, titles_on):
    a, b = make_user("Ada"), make_user("Bo")
    entry = _entry(client, a)
    r = client.post("/v1/ipregistry/titles", headers=auth(b),
                    json={"item_kind": "analysis", "title": "Stolen priority", "sha256": "b" * 64,
                          "vault_entry_ids": [entry["id"]]})
    if r.status_code in (200, 201):
        trail = client.get(f"/v1/ipregistry/items/{r.json()['id']}/trail", headers=auth(b))
        text = json.dumps(trail.json())
        assert entry["seal_id"] not in text and entry["id"] not in json.dumps(trail.json()["trail"]), text
    else:
        assert r.status_code in (403, 404, 422), r.text
