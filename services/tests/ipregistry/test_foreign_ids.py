"""W3-DEF-2: ids of other modules' rows (vault entries, ledger subjects) are not permissions."""
import base64
import hashlib
import json

import pytest

from agora.core.groups import create_group
from agora.modules.ipregistry import api
from agora.modules.ipregistry.models import IPTitle
from tests.conftest import auth

H = hashlib.sha256(b"analysis").hexdigest()
PK = base64.b64encode(b"k" * 32).decode()
ENV = {"v": 1, "epk": PK, "nonce": "bm9uY2U=", "ct": "Y3Q="}


def _entry(client, owner) -> dict:
    assert client.put("/v1/vault/keys/me", json={"public_key": PK}, headers=auth(owner)).status_code == 200
    r = client.post("/v1/vault/entries", headers=auth(owner),
                    json={"ciphertext": base64.b64encode(b"x").decode(), "nonce": "bm9uY2U=",
                          "owner_wrapped_key": ENV, "sha256": hashlib.sha256(b"idea").hexdigest()})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_title_refuses_vault_entries_of_others(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")
    a, b = make_user(), make_user()
    entry = _entry(client, a)
    body = {"item_kind": "analysis", "title": "T", "sha256": H}
    foreign = client.post("/v1/ipregistry/titles", headers=auth(b), json={**body, "vault_entry_ids": [entry["id"]]})
    unknown = client.post("/v1/ipregistry/titles", headers=auth(b), json={**body, "vault_entry_ids": ["nope"]})
    assert foreign.status_code == unknown.status_code == 403
    assert foreign.json() == unknown.json() and entry["seal_id"] not in foreign.text  # no existence oracle
    assert db.query(IPTitle).count() == 0
    # the owner may cite their own entry, and its timestamp shows on the trail
    own = client.post("/v1/ipregistry/titles", headers=auth(a), json={**body, "vault_entry_ids": [entry["id"]]})
    assert own.status_code == 200, own.text
    trail = client.get(f"/v1/ipregistry/items/{own.json()['id']}/trail", headers=auth(a)).json()["trail"]
    assert [e["seal_id"] for e in trail if e["source"] == "vault"] == [entry["seal_id"]]


def test_records_api_refuses_too_and_trail_skips_stored_foreign_ids(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")
    a, b = make_user(), make_user()
    entry = _entry(client, a)
    with pytest.raises(PermissionError):
        api.register(db, b.id, "idea", "t", H, "CC0", [], {"vault_entry_ids": [entry["id"]]})
    with pytest.raises(PermissionError):
        api.create_title(db, b.id, "analysis", "T", H, meta={"vault_entry_ids": [entry["id"]]})
    # a row stored before the check existed must not leak either
    t = api.create_title(db, b.id, "analysis", "T", H)
    row = db.get(IPTitle, t["id"])
    row.meta = {**row.meta, "vault_entry_ids": [entry["id"]]}
    db.commit()
    r = client.get(f"/v1/ipregistry/items/{t['id']}/trail/export", headers=auth(b))
    assert r.status_code == 200
    text = json.dumps(r.json())
    assert entry["seal_id"] not in text and entry["id"] not in text and a.id not in text


def test_ledger_subject_of_a_group_you_are_not_in_is_not_shown(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")
    owner, member, outsider = make_user(), make_user(), make_user()
    g = create_group(db, "Lab", owner.id, [member.id])
    db.commit()
    from agora.modules.ledger import api as ledger_api

    c = ledger_api.log_contribution(db, g.id, "proj1", owner.id, "code", "secret method", hashes=["f" * 64])
    db.commit()
    seen = {}
    for u in (member, outsider):
        t = client.post("/v1/ipregistry/titles", headers=auth(u),
                        json={"item_kind": "code", "title": "T", "sha256": H, "ledger_subject_id": "proj1"}).json()
        tr = client.get(f"/v1/ipregistry/items/{t['id']}/trail", headers=auth(u)).json()["trail"]
        rec = client.post("/v1/ipregistry/records", headers=auth(u),
                          json={"kind": "code", "title": "S", "sha256": H, "license": "MIT",
                                "ledger_subject_id": "proj1"}).json()
        seen[u.id] = ([e["ref"]["ledger_contribution_id"] for e in tr if e["source"] == "ledger"],
                      [e["id"] for e in rec["ledger_contributions"]])
    assert seen[member.id] == ([c["id"]], [c["id"]])
    assert seen[outsider.id] == ([], [])
