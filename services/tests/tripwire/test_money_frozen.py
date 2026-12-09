import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.modules.escrow import rules, settlement
from agora.modules.escrow import service as escrow_service
from agora.modules.payments import api as papi
from agora.modules.tripwire import api
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _money_modules_on(monkeypatch):
    """Freezes are tested on the money routes themselves, so the money modules must be on (core.release; at launch
    they answer 404 before any freeze, tests/release)."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    monkeypatch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")


@pytest.fixture
def frozen(db, make_user):
    a = make_user("A", is_admin=True)
    api.set_switch(db, "payments", True, "incident", a.id)
    db.commit()
    return a


def test_checkout_refused_when_frozen(client, db, frozen):
    g = groups.create_group(db, "G", frozen.id, [])
    db.commit()
    wid = client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(frozen)).json()["wallet_id"]
    r = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100}, headers=auth(frozen))
    assert r.status_code == 503 and r.json()["detail"] == "paused by operator"
    api.set_switch(db, "payments", False, "resolved", frozen.id)
    db.commit()
    assert client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100},
                       headers=auth(frozen)).status_code == 200


def test_payments_api_refuses_when_frozen(db, frozen):
    w = papi.get_or_create_wallet(db, "user", frozen.id)["wallet_id"]
    w2 = papi.get_or_create_wallet(db, "user", "someone")["wallet_id"]
    for call in (lambda: papi.charge_wallet(db, w, 1, "m", "k1"), lambda: papi.transfer_between_wallets(db, w, w2, 1, "m", "k2"),
                 lambda: papi.create_checkout(db, w, frozen.id, 100)):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 503


def test_env_break_glass_freezes_payments(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_KILL_SWITCHES", "payments")
    a = make_user("A")
    w = papi.get_or_create_wallet(db, "user", a.id)["wallet_id"]
    db.commit()
    r = client.post(f"/v1/payments/wallets/{w}/checkout", json={"amount_minor": 100}, headers=auth(a))
    assert r.status_code == 503


def test_escrow_money_steps_refused_when_frozen(client, db, frozen):
    for call in (lambda: escrow_service.fund(db, "d", frozen.id), lambda: settlement.approve_release(db, "d", "m", frozen.id),
                 lambda: settlement.cosign(db, "d", "m", frozen.id), lambda: settlement.apply_resolution(db, "x", {}),
                 lambda: rules.release_on_check(db, "d", "m", frozen.id)):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 503 and exc.value.detail == "paused by operator"
    assert rules.tick(db) == []
    r = client.post("/v1/escrow/deals/nope/fund", json={}, headers=auth(frozen))
    assert r.status_code == 503
