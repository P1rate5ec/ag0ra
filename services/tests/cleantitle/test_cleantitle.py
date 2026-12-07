import hashlib
import itertools

import pytest

from agora.modules.cleantitle import api
from agora.modules.ipregistry import api as ip
from tests.conftest import auth


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _confirmed(db, u, kind, name, licence=None, **kw):
    t = ip.create_title(db, u.id, kind, name, _h(name))
    if licence:
        ip.attach_terms(db, t["id"], u.id, licence, **kw)
    return t["id"]


def test_research_only_data_in_commercial_model(db, make_user):
    u = make_user()
    model = _confirmed(db, u, "model", "M")
    data = _confirmed(db, u, "dataset", "D", "research-only")
    edge = ip.add_derived_from(db, model, u.id, parent_item_id=data, consent_ref="consent-form-v2")
    r = api.check(db, model, "commercial", actor_id=u.id)
    assert r["status"] == "conflicts" and r["seal_id"]
    f = next(f for f in r["findings"] if f["code"] == "research_only")
    assert f["edge"]["id"] == edge["id"] and f["severity"] == "conflict"
    assert "cannot detect undeclared training data" in r["statement"]
    assert api.check(db, model, "research")["status"] == "clean"


def test_clean_warnings_and_externals(db, make_user):
    u, c = make_user(), make_user()
    model = _confirmed(db, u, "model", "M")
    code = ip.create_title(db, u.id, "code", "C", _h("C"), meta={"contributor_ids": [c.id]})["id"]  # asserted
    ip.attach_terms(db, code, u.id, "MIT")
    ip.add_derived_from(db, model, u.id, parent_item_id=code)
    ip.add_derived_from(db, model, u.id, external={"name": "Some crawl", "kind": "dataset"})  # no licence, no url
    ip.add_derived_from(db, model, u.id, external={"name": "Wiki", "url": "https://example.org", "kind": "dataset"},
                        licence="CC-BY", consent_ref="n/a public")
    r = api.check(db, model, {"purpose": "commercial"})
    codes = {f["code"] for f in r["findings"]}
    assert {"unverified_upstream_claim", "missing_licence", "unknown_external_source", "missing_consent_record"} <= codes
    assert r["status"] == "conflicts"  # missing licence for commercial use
    r2 = api.check(db, model, "research")
    assert r2["status"] == "warnings"


def test_cycle_safe_and_depth_limited(db, make_user):
    u = make_user()
    ids = [_confirmed(db, u, "model", f"M{i}", "CC0") for i in range(12)]
    for a, b in itertools.pairwise(ids):
        ip.add_derived_from(db, a, u.id, parent_item_id=b)
    ip.add_derived_from(db, ids[-1], u.id, parent_item_id=ids[0])  # cycle
    r = api.check(db, ids[0], "commercial")
    assert any(f["code"] == "depth_limit_reached" for f in r["findings"])
    assert len({x.get("title_id") for x in r["upstream"]}) <= 12


def test_expired_and_field(db, make_user):
    u = make_user()
    model = _confirmed(db, u, "model", "M")
    d1 = _confirmed(db, u, "code", "D1", "CC-BY", expires_on="2021-01-01")
    d2 = _confirmed(db, u, "code", "D2", "commercial-field", field_of_use="oncology")
    ip.add_derived_from(db, model, u.id, parent_item_id=d1)
    ip.add_derived_from(db, model, u.id, parent_item_id=d2)
    codes = {f["code"] for f in api.check(db, model, {"purpose": "commercial", "field": "cardiology"})["findings"]}
    assert {"expired", "field_of_use"} <= codes


def test_routes_access_and_attach(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_CLEANTITLE", "1")
    u, s = make_user(), make_user()
    model = _confirmed(db, u, "model", "M")
    db.commit()
    assert client.post("/v1/cleantitle/check", json={"item_id": model}, headers=auth(s)).status_code == 404
    r = client.post("/v1/cleantitle/check", json={"item_id": model, "purpose": "commercial"}, headers=auth(u))
    assert r.status_code == 200, r.text
    rid = r.json()["report_id"]
    assert r.json()["status"] == "clean"
    assert client.get(f"/v1/cleantitle/reports/{rid}", headers=auth(s)).status_code == 404
    from agora.modules.escrow import api as escrow_api

    monkeypatch.setattr(escrow_api, "deal_status", lambda db, d: {"created_by": u.id, "seller_id": u.id, "buyer_id": s.id})
    a = client.post(f"/v1/cleantitle/reports/{rid}/attach", json={"deal_id": "d1"}, headers=auth(u))
    assert a.status_code == 200 and a.json()["deal_id"] == "d1"
    assert api.reports_for_deal(db, "d1")[0]["report_id"] == rid


def test_missing_title_raises(db):
    with pytest.raises(LookupError):
        api.check(db, "nope", "research")
