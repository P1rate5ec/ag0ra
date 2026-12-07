import hashlib

import pytest

from agora.core.groups import create_group
from agora.modules.ipregistry import api
from tests.conftest import auth

H = hashlib.sha256(b"model weights").hexdigest()
D = hashlib.sha256(b"dataset").hexdigest()


def test_shares_must_sum_exactly(db, make_user):
    a, b = make_user(), make_user()
    with pytest.raises(ValueError):
        api.create_title(db, a.id, "model", "M", H, [{"user_id": a.id, "share_bps": 5000},
                                                       {"user_id": b.id, "share_bps": 4999}])
    t = api.create_title(db, a.id, "model", "M", H, [{"user_id": a.id, "share_bps": 5000},
                                                       {"user_id": b.id, "share_bps": 5000}])
    assert t["status"] == "asserted" and t["awaiting_cosign"] == [b.id]
    assert "does not settle who owns" in t["statement"] and "university" in t["statement"]
    t = api.cosign_title(db, t["id"], b.id)
    assert t["status"] == "confirmed"
    with pytest.raises(PermissionError):
        api.cosign_title(db, t["id"], make_user().id)


def test_contributors_must_cosign_solo_claim(db, make_user):
    a, c = make_user(), make_user()
    t = api.create_title(db, a.id, "code", "C", H, None, meta={"contributor_ids": [c.id]})
    assert t["status"] == "asserted" and t["status_label"] == "asserted, not confirmed"
    assert api.cosign_title(db, t["id"], c.id)["status"] == "confirmed"


def test_dispute_uses_governance(db, make_user):
    a, b = make_user(), make_user()
    t = api.create_title(db, a.id, "dataset", "D", D, None, meta={"contributor_ids": [b.id]})
    t = api.dispute_title(db, t["id"], b.id, "I made half of this")
    assert t["status"] == "disputed" and t["dispute_id"]


def test_terms_versioning_and_transfer(db, make_user):
    a, buyer = make_user(), make_user()
    t = api.create_title(db, a.id, "dataset", "D", D)
    v1 = api.attach_terms(db, t["id"], a.id, "CC-BY")
    v2 = api.attach_terms(db, t["id"], a.id, "commercial-field", field_of_use="oncology")
    assert (v1["version"], v2["version"]) == (1, 2) and v2["seal_id"]
    assert api.active_terms(db, t["id"])["licence_key"] == "commercial-field"
    with pytest.raises(ValueError):
        api.attach_terms(db, t["id"], a.id, "commercial-field")
    tr = api.record_transfer(db, t["id"], a.id, buyer.id, "deal1", v2["id"])
    assert tr["to_owner"] == buyer.id and tr["terms_id"] == v2["id"]
    page = api.get_title(db, t["id"])
    assert page["owners"][0]["user_id"] == buyer.id and page["owners"][0]["share_bps"] == 10000
    assert page["transfers"][0]["data"]["deal_id"] == "deal1"
    assert page["terms"]["id"] == v2["id"]  # terms travel with the item


@pytest.mark.parametrize("key,kw,use,expected", [
    ("research-only", {}, "commercial", "research_only"),
    ("CC-BY-NC", {}, "commercial", "non_commercial"),
    ("commercial-field", {"field_of_use": "oncology"}, {"purpose": "commercial", "field": "cardiology"}, "field_of_use"),
    ("CC-BY", {"expires_on": "2020-01-01"}, "research", "expired"),
    ("custom", {}, "commercial", "unknown_properties"),
])
def test_terms_conflicts(db, make_user, key, kw, use, expected):
    a = make_user()
    t = api.create_title(db, a.id, "dataset", "D", D)
    terms = api.attach_terms(db, t["id"], a.id, key, custom_text="x" if key == "custom" else None, **kw)
    assert expected in api.terms_conflicts(terms, use)


def test_no_conflict_and_missing():
    assert api.terms_conflicts(None, "research") == ["missing_licence"]
    assert api.terms_conflicts({"properties": {"commercial": True, "derivatives": True}}, "commercial") == []


def test_trail_and_routes(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")
    a, m, s = make_user(), make_user(), make_user()
    g = create_group(db, "Lab", a.id, [m.id])
    db.commit()
    body = {"item_kind": "dataset", "title": "D", "sha256": D, "group_id": g.id,
            "owners": [{"user_id": a.id, "share_bps": 10000}]}
    r = client.post("/v1/ipregistry/titles", json=body, headers=auth(a))
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    assert client.post(f"/v1/ipregistry/titles/{tid}/terms", json={"licence_key": "MIT"}, headers=auth(a)).status_code == 200
    assert client.post(f"/v1/ipregistry/titles/{tid}/terms", json={"licence_key": "MIT"}, headers=auth(m)).status_code == 403
    assert client.get(f"/v1/ipregistry/titles/{tid}", headers=auth(s)).status_code == 404
    tr = client.get(f"/v1/ipregistry/items/{tid}/trail", headers=auth(m)).json()["trail"]
    kinds = {(e["source"], e["kind"]) for e in tr}
    assert ("seal", "sealed") in kinds and ("registry", "terms_attached") in kinds
    ex = client.get(f"/v1/ipregistry/items/{tid}/trail/export", headers=auth(a)).json()
    assert ex["proofs"] and "not a patent" in ex["statement"]


def test_flag_off(client, make_user):
    a = make_user()
    assert client.get("/v1/ipregistry/licences", headers=auth(a)).status_code == 404


def test_user_deleted_anonymises_titles(db, make_user):
    a, b = make_user(), make_user()
    t = api.create_title(db, a.id, "code", "C", H, [{"user_id": a.id, "share_bps": 6000},
                                                      {"user_id": b.id, "share_bps": 4000}])
    assert api.export_user_data(db, b.id)["titles"][0]["id"] == t["id"]
    api.delete_user_data(db, b.id)
    page = api.get_title(db, t["id"])
    assert page["owners"][1] == {**page["owners"][1], "user_id": None, "name": "(deleted account)", "share_bps": 4000}
    assert api.export_user_data(db, b.id)["titles"] == []


def test_derived_from_validation(db, make_user):
    a = make_user()
    t = api.create_title(db, a.id, "model", "M", H)
    with pytest.raises(ValueError):
        api.add_derived_from(db, t["id"], a.id)
    with pytest.raises(ValueError):
        api.add_derived_from(db, t["id"], a.id, parent_item_id=t["id"])
    e = api.add_derived_from(db, t["id"], a.id, external={"name": "ImageNet", "url": "https://x"}, licence="research")
    assert e["licence"] == "research-only" and api.provenance(db, t["id"])[0]["id"] == e["id"]
