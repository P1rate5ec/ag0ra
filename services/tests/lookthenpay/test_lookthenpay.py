import base64
import hashlib

import pytest
from fastapi import HTTPException

from agora.core import sideeffects
from agora.modules.escrow import api as escrow
from agora.modules.escrow import compliance, providers
from agora.modules.lookthenpay import checker, service
from agora.modules.seal import api as seal
from tests.conftest import auth

SHA = hashlib.sha256(b"dataset.parquet").hexdigest()
KEY = base64.b64encode(b"k" * 32).decode()
ASSERTIONS = [{"id": "rows", "kind": "row_count_at_least", "params": {"min": 1000}},
              {"id": "cols", "kind": "columns_include", "params": {"columns": ["age", "dx"]}},
              {"id": "hash", "kind": "sha256_equals", "params": {"sha256": SHA}}]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    providers.set_providers()
    compliance.set_config()
    checker.set_backends()
    monkeypatch.setenv("AGORA_FLAG_LOOKTHENPAY", "1")
    yield
    providers.set_providers()
    checker.set_backends()


def _measured(rows=5000, cols=("age", "dx", "site")):
    checker.get_ground().measured[SHA] = {"rows": rows, "columns": list(cols)}


def _funded(db, buyer, seller):
    listing = service.create_listing(db, seller.id, "Cohort", {"licence": "internal research"}, ASSERTIONS, SHA,
                                     50_000)
    p = service.start_purchase(db, listing.id, buyer.id)
    service.deposit(db, p.id, seller.id, KEY, "s3://bucket/cohort.enc")
    service.fund(db, p.id, buyer.id)
    escrow.mark_funded(db, p.deal_id)
    return p


def test_pass_exchanges_key_and_money_together(db, make_user):
    buyer, seller = make_user(), make_user()
    _measured()
    p = _funded(db, buyer, seller)
    assert not seal.is_released(db, p.key_seal_id)
    p = service.run_check(db, p.id, buyer.id)
    assert p.state == "exchanged" and p.results == {"rows": True, "cols": True, "hash": True}
    assert seal.is_released(db, p.key_seal_id)
    sideeffects.drain(db)  # the provider payout runs after commit (audit C2)
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "released"
    assert service.key_for_buyer(db, p.id, buyer.id) == b"k" * 32
    assert service.run_check(db, p.id, buyer.id).state == "exchanged"  # idempotent
    assert len([c for c in providers.get_card_provider().calls if c[0] == "release"]) == 1


def test_fail_refunds_and_wipes(db, make_user):
    buyer, seller = make_user(), make_user()
    _measured(rows=10)
    p = _funded(db, buyer, seller)
    p = service.run_check(db, p.id, seller.id)
    assert p.state == "refunded" and p.results["rows"] is False and p.results["cols"] is True
    assert set(p.results.values()) <= {True, False}  # pass/fail only, no measured values
    assert not seal.is_released(db, p.key_seal_id)
    assert checker.get_ground().sessions[p.ground_session_id]["wiped"]
    sideeffects.drain(db)
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "refunded"
    with pytest.raises(HTTPException):
        service.key_for_buyer(db, p.id, buyer.id)


def test_payment_failure_after_commit_is_retried_and_pays_once(db, make_user, monkeypatch):
    """Audit C2: the provider payout runs after commit with a server-only key. The exchange commits key + payout
    intent together; a processor outage leaves the milestone `releasing` and the outbox retries with the same key."""
    buyer, seller = make_user(), make_user()
    _measured()
    p = _funded(db, buyer, seller)
    fake = providers.get_card_provider()
    real_release = fake.release

    def boom(*a, **kw):
        raise RuntimeError("processor down")

    monkeypatch.setattr(fake, "release", boom)
    p = service.run_check(db, p.id, buyer.id)
    assert p.state == "exchanged" and seal.is_released(db, p.key_seal_id)
    sideeffects.drain(db)
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "releasing"  # payout pending, not lost
    monkeypatch.setattr(fake, "release", real_release)
    sideeffects.drain(db)  # retry
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "released"
    assert len([c for c in fake.calls if c[0] == "release"]) == 1


def test_key_failure_means_no_payment(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    _measured()
    p = _funded(db, buyer, seller)

    def boom(*a, **kw):
        raise PermissionError("seal service error")

    monkeypatch.setattr(seal, "approve_release", boom)
    p = service.run_check(db, p.id, buyer.id)
    assert p.state == "exchange_failed"
    assert not [c for c in providers.get_card_provider().calls if c[0] == "release"]
    p = service.abandon(db, p.id, buyer.id)
    assert p.state == "refunded"
    sideeffects.drain(db)
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "refunded"


def test_check_needs_locked_money_and_wipe_failure_still_refunds(db, make_user):
    buyer, seller = make_user(), make_user()
    _measured(rows=1)
    listing = service.create_listing(db, seller.id, "C", {}, ASSERTIONS, SHA, 1000)
    p = service.start_purchase(db, listing.id, buyer.id)
    service.deposit(db, p.id, seller.id, KEY)
    with pytest.raises(HTTPException):
        service.run_check(db, p.id, buyer.id)  # not funded
    service.fund(db, p.id, buyer.id)
    escrow.mark_funded(db, p.deal_id)
    checker.get_ground().fail_wipe = True
    p = service.run_check(db, p.id, buyer.id)
    assert p.state == "refunded" and p.error == "wipe pending"


def test_routes_flag_and_ownership(client, db, make_user, monkeypatch):
    buyer, seller, other = make_user(), make_user(), make_user()
    _measured()
    body = {"title": "Cohort", "assertions": ASSERTIONS, "artifact_sha256": SHA, "price_minor": 1000}
    r = client.post("/v1/lookthenpay/listings", json=body, headers=auth(seller))
    assert r.status_code == 200, r.text
    lid = r.json()["id"]
    pid = client.post(f"/v1/lookthenpay/listings/{lid}/purchase", headers=auth(buyer)).json()["id"]
    assert client.get(f"/v1/lookthenpay/purchases/{pid}", headers=auth(other)).status_code == 404
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/deposit", json={"key_b64": KEY},
                       headers=auth(buyer)).status_code == 403
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/deposit", json={"key_b64": KEY}, headers=auth(seller))
    assert r.status_code == 200 and r.json()["state"] == "deposited"
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).status_code == 404
    monkeypatch.setenv("AGORA_FLAG_LOOKTHENPAY", "0")
    assert client.get(f"/v1/lookthenpay/listings/{lid}", headers=auth(buyer)).status_code == 404


def test_bad_listing_rejected(db, make_user):
    seller = make_user()
    with pytest.raises(HTTPException):
        service.create_listing(db, seller.id, "x", {}, [{"kind": "vibes"}], SHA, 100)
    with pytest.raises(HTTPException):
        service.create_listing(db, seller.id, "x", {}, ASSERTIONS, "nothex", 100)
