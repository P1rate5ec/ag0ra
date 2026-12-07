import hashlib
import json

import pytest

from agora.core.models import EventLog
from agora.modules.escrow import api, providers, service
from agora.modules.escrow.models import EscrowDeal, EscrowEvent
from tests.conftest import auth

H = hashlib.sha256(b"results.csv").hexdigest()


def _body(seller, **kw):
    body = {"seller_id": seller.id, "title": "Re-run my analysis", "purpose": "analysis", "currency": "USD",
            "milestones": [{"amount_minor": 60_000, "description": "code", "condition": "hash_match",
                            "params": {"sha256": H}},
                           {"amount_minor": 40_001, "description": "report", "condition": "both_sign_off"}]}
    body.update(kw)
    return body


def _webhook(client, hold_ref, typ="funded"):
    fake = providers.get_card_provider()
    raw = json.dumps({"type": typ, "hold_ref": hold_ref}).encode()
    return client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": fake.sign(raw)})


def _accepted(client, buyer, seller):
    r = client.post("/v1/escrow/deals", json=_body(seller), headers=auth(buyer))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["state"] == "draft" and d["total_minor"] == 100_001 and d["fee_bps"] == 300
    assert "never holds" in d["notice"]
    client.post(f"/v1/escrow/deals/{d['id']}/propose", headers=auth(buyer))
    client.post(f"/v1/escrow/deals/{d['id']}/sign", headers=auth(buyer))
    r = client.post(f"/v1/escrow/deals/{d['id']}/sign", headers=auth(seller))
    assert r.json()["state"] == "accepted"
    return d["id"]


def _funded(client, buyer, seller):
    deal_id = _accepted(client, buyer, seller)
    r = client.post(f"/v1/escrow/deals/{deal_id}/fund", json={}, headers=auth(buyer))
    assert r.status_code == 200 and r.json()["checkout_url"]
    assert r.json()["state"] == "accepted"  # funded only when the partner confirms
    from agora.core.db import session_factory
    from agora.modules.escrow.models import EscrowDeal

    with session_factory()() as s:
        hold = s.get(EscrowDeal, deal_id).hold_ref
    assert _webhook(client, hold).json()["state"] == "funded"
    return deal_id


def test_happy_path_card(client, make_user, db):
    buyer, seller = make_user("B"), make_user("S")
    deal_id = _funded(client, buyer, seller)
    m1, m2 = [m["id"] for m in client.get(f"/v1/escrow/deals/{deal_id}", headers=auth(buyer)).json()["milestones"]]
    base = f"/v1/escrow/deals/{deal_id}/milestones"
    # only the seller delivers, only the buyer approves
    assert client.post(f"{base}/{m1}/deliver", json={"file_hashes": [H]}, headers=auth(buyer)).status_code == 403
    r = client.post(f"{base}/{m1}/deliver", json={"file_hashes": [H]}, headers=auth(seller))
    assert r.json()["state"] == "in_progress"
    assert client.post(f"{base}/{m1}/approve", headers=auth(seller)).status_code == 403
    r = client.post(f"{base}/{m1}/approve", headers=auth(buyer))
    assert r.status_code == 200
    ms = r.json()["milestones"][0]
    assert ms["state"] == "released" and ms["payout"]["fee"] == 1_800 and ms["payout"]["seller_net"] == 58_200
    client.post(f"{base}/{m1}/approve", headers=auth(buyer))  # idempotent
    client.post(f"{base}/{m2}/deliver", json={}, headers=auth(seller))
    r = client.post(f"{base}/{m2}/approve", headers=auth(buyer))
    d = r.json()
    assert d["state"] == "closed" and d["outcome"] == "released"
    assert d["milestones"][1]["payout"]["fee"] == 1_200  # 40001 * 3% = 1200.03
    releases = [c for c in providers.get_card_provider().calls if c[0] == "release"]
    assert len(releases) == 2
    audit = client.get(f"/v1/escrow/deals/{deal_id}/audit", headers=auth(seller)).json()
    states = [a["to"] for a in audit]
    for s in ("draft", "proposed", "accepted", "funded", "in_progress", "released", "closed"):
        assert s in states
    assert db.query(EventLog).filter(EventLog.type == "escrow.closed").count() == 1


def test_hash_mismatch_blocks_release(client, make_user):
    buyer, seller = make_user(), make_user()
    deal_id = _funded(client, buyer, seller)
    m1 = client.get(f"/v1/escrow/deals/{deal_id}", headers=auth(buyer)).json()["milestones"][0]["id"]
    client.post(f"/v1/escrow/deals/{deal_id}/milestones/{m1}/deliver", json={"file_hashes": ["a" * 64]},
                headers=auth(seller))
    r = client.post(f"/v1/escrow/deals/{deal_id}/milestones/{m1}/approve", headers=auth(buyer))
    assert r.status_code == 409 and "SHA-256" in r.json()["detail"]


def test_outsider_cannot_see_or_act(client, make_user):
    buyer, seller, eve = make_user(), make_user(), make_user()
    deal_id = _accepted(client, buyer, seller)
    assert client.get(f"/v1/escrow/deals/{deal_id}", headers=auth(eve)).status_code == 404
    assert client.post(f"/v1/escrow/deals/{deal_id}/fund", json={}, headers=auth(eve)).status_code == 404
    assert client.post(f"/v1/escrow/deals/{deal_id}/fund", json={}, headers=auth(seller)).status_code == 403


def test_agents_cannot_sign_or_fund(client, make_user):
    seller = make_user()
    bot = make_user("Bot", is_agent=True)
    r = client.post("/v1/escrow/deals", json=_body(seller), headers=auth(bot))
    assert r.status_code == 403


def test_mobile_checkout_refused(client, make_user):
    buyer, seller = make_user(), make_user()
    deal_id = _accepted(client, buyer, seller)
    r = client.post(f"/v1/escrow/deals/{deal_id}/fund", json={}, headers={**auth(buyer), "X-Agora-Client": "ios"})
    assert r.status_code == 403


def test_cancel_only_before_funding(client, make_user):
    buyer, seller = make_user(), make_user()
    deal_id = _funded(client, buyer, seller)
    assert client.post(f"/v1/escrow/deals/{deal_id}/cancel", headers=auth(buyer)).status_code == 409
    d2 = client.post("/v1/escrow/deals", json=_body(seller), headers=auth(buyer)).json()["id"]
    assert client.post(f"/v1/escrow/deals/{d2}/cancel", headers=auth(seller)).json()["state"] == "cancelled"


def test_bad_webhook_signature(client, make_user):
    raw = b'{"type":"funded","hold_ref":"x"}'
    assert client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": "nope"}).status_code == 400


def test_idempotent_transitions(db, make_user):
    buyer, seller = make_user(), make_user()
    out = api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 500}])
    did = out["id"]
    service.propose(db, did, buyer.id)
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    service.fund(db, did, buyer.id, idem_key="k1")
    service.fund(db, did, buyer.id, idem_key="k1")
    assert len([c for c in providers.get_card_provider().calls if c[0] == "create_hold"]) == 1
    actions = [e.action for e in db.query(EscrowEvent).filter(EscrowEvent.deal_id == did)]
    assert actions.count("proposed") == 1 and actions.count("signed") == 2 and actions.count("accepted") == 1


def test_validation_and_limits(db, make_user):
    from agora.core.errors import BadRequest, Forbidden

    buyer, seller = make_user(), make_user()
    with pytest.raises(BadRequest):
        api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 2_000_000}])  # over per-deal cap
    with pytest.raises(BadRequest):
        api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 10, "condition": "hash_match"}])
    with pytest.raises(BadRequest):
        api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 10}], currency="BTC")
    with pytest.raises(Forbidden):
        api.create_deal(db, make_user().id, seller.id, "t", [{"amount_minor": 10}], buyer_id=buyer.id)
    # per-user open cap: 3 x 900k open > 2.5M
    for _ in range(2):
        d = api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 900_000}])
        service.propose(db, d["id"], buyer.id)
    with pytest.raises(BadRequest):
        api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 900_000}])


def test_sanctions_and_kyc_hooks(db, make_user):
    from agora.core.errors import Forbidden
    from agora.modules.escrow import compliance

    buyer, seller = make_user(), make_user()
    d = api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 400_000}])
    deal = service.get_deal(db, d["id"])
    assert compliance.kyc_required(deal)
    compliance.get_config().sanctioned_user_ids.add(seller.id)
    with pytest.raises(Forbidden):
        api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 10}])


def test_export_user_data(db, make_user):
    buyer, seller, other = make_user(), make_user(), make_user()
    api.create_deal(db, buyer.id, seller.id, "mine", [{"amount_minor": 10}])
    data = api.export_user_data(db, seller.id)
    assert len(data["escrow_deals"]) == 1 and data["escrow_deals"][0]["audit"]
    assert api.export_user_data(db, other.id) == {"escrow_deals": []}


def test_blocked_users_cannot_deal(db, make_user, monkeypatch):
    import sys
    import types

    from agora.core.errors import Forbidden

    mod = types.ModuleType("agora.modules.moderation.api")
    mod.is_blocked = lambda db, a, b: True
    monkeypatch.setitem(sys.modules, "agora.modules.moderation.api", mod)
    pkg = sys.modules.get("agora.modules.moderation") or types.ModuleType("agora.modules.moderation")
    monkeypatch.setattr(pkg, "api", mod, raising=False)
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", pkg)
    with pytest.raises(Forbidden):
        api.create_deal(db, make_user().id, make_user().id, "t", [{"amount_minor": 10}])


def test_fund_twice_without_key_is_noop(db, make_user):
    buyer, seller = make_user(), make_user()
    did = api.create_deal(db, buyer.id, seller.id, "t", [{"amount_minor": 500}])["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    a = service.fund(db, did, buyer.id)
    b = service.fund(db, did, buyer.id)
    assert a["state"] == b["state"] == "accepted"
    assert len([c for c in providers.get_card_provider().calls if c[0] == "create_hold"]) == 1


def test_kyc_gate_on_release(client, make_user, db):
    from agora.modules.escrow import compliance

    compliance.get_config().kyc_threshold_minor = 1_000
    buyer, seller = make_user(), make_user()
    deal_id = _funded(client, buyer, seller)
    m1 = client.get(f"/v1/escrow/deals/{deal_id}", headers=auth(buyer)).json()["milestones"][0]["id"]
    client.post(f"/v1/escrow/deals/{deal_id}/milestones/{m1}/deliver", json={"file_hashes": [H]}, headers=auth(seller))
    r = client.post(f"/v1/escrow/deals/{deal_id}/milestones/{m1}/approve", headers=auth(buyer))
    assert r.status_code == 409 and "identity" in r.json()["detail"]
    from agora.core.db import session_factory
    from agora.modules.escrow.models import EscrowDeal

    with session_factory()() as s:
        hold = s.get(EscrowDeal, deal_id).hold_ref
    _webhook(client, hold, "kyc_cleared")
    assert client.post(f"/v1/escrow/deals/{deal_id}/milestones/{m1}/approve", headers=auth(buyer)).status_code == 200


def test_fake_card_webhook_refused_in_production(client, monkeypatch):  # SEC-022
    from agora.core.config import get_settings

    raw = json.dumps({"type": "funded", "hold_ref": "x"}).encode()
    sig = providers.get_card_provider().sign(raw)
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    try:
        r = client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": sig})
        assert r.status_code == 404
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def _licence_deal(client, buyer, seller, monkeypatch, record_transfer):
    from agora.modules.ipregistry import api as ipr

    monkeypatch.setenv("AGORA_FLAG_IP_TITLES", "1")
    monkeypatch.setattr(ipr, "record_transfer", record_transfer)
    monkeypatch.setattr(ipr, "active_terms", lambda db, i: {"id": "t1"})
    body = _body(seller, milestones=[{"amount_minor": 5_000, "description": "x", "condition": "both_sign_off"}],
                 card={"licence": {"terms": "non-commercial", "ipregistry_record_ids": ["rec1"]}})
    d = client.post("/v1/escrow/deals", json=body, headers=auth(buyer)).json()
    did = d["id"]
    client.post(f"/v1/escrow/deals/{did}/propose", headers=auth(buyer))
    client.post(f"/v1/escrow/deals/{did}/sign", headers=auth(buyer))
    client.post(f"/v1/escrow/deals/{did}/sign", headers=auth(seller))
    client.post(f"/v1/escrow/deals/{did}/fund", json={}, headers=auth(buyer))
    from agora.core.db import session_factory
    with session_factory()() as s:
        hold = s.get(EscrowDeal, did).hold_ref
    _webhook(client, hold)
    return did, client.get(f"/v1/escrow/deals/{did}", headers=auth(buyer)).json()["milestones"][0]["id"]


def test_completion_records_ip_transfer(client, make_user, monkeypatch):
    buyer, seller = make_user("B"), make_user("S")
    calls = []
    did, m = _licence_deal(client, buyer, seller, monkeypatch, lambda *a: calls.append(a) or {})
    base = f"/v1/escrow/deals/{did}/milestones/{m}"
    client.post(f"{base}/deliver", json={}, headers=auth(seller))
    r = client.post(f"{base}/approve", headers=auth(buyer))
    assert r.json()["state"] == "closed"
    assert len(calls) == 1
    assert calls[0][1:] == ("rec1", seller.id, buyer.id, did, "t1")


def test_no_ip_transfer_on_refund(client, make_user, monkeypatch):
    buyer, seller = make_user("B"), make_user("S")
    calls = []
    did, _ = _licence_deal(client, buyer, seller, monkeypatch, lambda *a: calls.append(a) or {})
    client.post(f"/v1/escrow/deals/{did}/cancel", headers=auth(buyer))
    assert calls == []


def test_failing_ip_transfer_does_not_block_release(client, make_user, monkeypatch):
    buyer, seller = make_user("B"), make_user("S")

    def boom(*a):
        raise RuntimeError("registry down")

    did, m = _licence_deal(client, buyer, seller, monkeypatch, boom)
    base = f"/v1/escrow/deals/{did}/milestones/{m}"
    client.post(f"{base}/deliver", json={}, headers=auth(seller))
    d = client.post(f"{base}/approve", headers=auth(buyer)).json()
    assert d["state"] == "closed" and d["outcome"] == "released"
