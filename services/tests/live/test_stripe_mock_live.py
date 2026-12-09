"""Stripe request/response shapes against stripe-mock (Stripe's official mock server, driven by Stripe's OpenAPI
spec). Skipped unless AGORA_LIVE_STRIPE_MOCK_URL is set (scripts/live_money.sh). No Stripe account, no real key:
stripe-mock accepts any `sk_test_` string and moves nothing. stripe-mock validates parameter names and types
and returns fixture objects; it is NOT stateful and does not prove Stripe's business rules (payout timing,
negative balances, Connect approval), which only Stripe's own test mode and written approval can.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time

import httpx
import pytest

from agora.modules.escrow import api as escrow_api
from agora.modules.escrow import compliance, providers, service, settlement
from agora.modules.escrow.stripe_connect import StripeConnectEscrow, StripeError, httpx_transport
from agora.modules.payments.providers.stripe import StripeProvider

MOCK = os.environ.get("AGORA_LIVE_STRIPE_MOCK_URL", "")
pytestmark = pytest.mark.skipif(not MOCK, reason="needs stripe-mock (scripts/live_money.sh)")
FAKE_KEY = "sk_test_123"  # stripe-mock's documented placeholder; not a real key
WHSEC = "whsec_test_only_not_a_secret"


class Recorder:
    """Wraps the real httpx transport to keep what was sent (the assertions are on Stripe's own replies)."""

    def __init__(self) -> None:
        self.inner = httpx_transport(FAKE_KEY)
        self.sent: list[tuple[str, str, dict, dict]] = []

    def __call__(self, method, url, form, headers):
        self.sent.append((method, url, dict(form), dict(headers)))
        return self.inner(method, url, form, headers)


@pytest.fixture
def stripe() -> tuple[StripeConnectEscrow, Recorder]:
    rec = Recorder()
    return StripeConnectEscrow(rec, webhook_secret=WHSEC, api_base=MOCK), rec


def _signed(event: dict, secret: str = WHSEC, ts: int | None = None) -> tuple[bytes, str]:
    body = json.dumps(event).encode()
    ts = int(time.time()) if ts is None else ts
    return body, f"t={ts},v1={hmac.new(secret.encode(), f'{ts}.'.encode() + body, hashlib.sha256).hexdigest()}"


def test_connect_flow_shapes_on_stripe_mock(stripe):
    s, rec = stripe
    onboard = s.onboard_seller("u_1", "seller@example.org", "CA", "https://agora.example/r",
                               "https://agora.example/f", "onboard:u_1")
    assert onboard["account"].startswith("acct_") and onboard["onboarding_url"].startswith("https://")
    acct = onboard["account"]
    status = s.account_status(acct)
    assert status["account"].startswith("acct_")

    hold = s.create_hold("deal_1", 12_345, "CAD", "fund:deal_1", seller_account=acct)
    assert hold["ref"].startswith("pi_") and hold["client_secret"]
    rel = s.release(hold["ref"], acct, 12_345, 370, "release:m1", currency="CAD")
    assert rel["ref"].startswith("po_") and rel["fee_to_invoice"] == 370
    # Kimi C4: the adapter reports Stripe's own payout status (paid only when Stripe says paid), never "paid" by default
    from agora.modules.escrow.stripe_connect import PAYOUT_STATUS

    assert rel["status"] == PAYOUT_STATUS.get(str(rel["payout_status"]), "pending")
    ref = s.refund(hold["ref"], 5_000, "refund:m2", seller_account=acct)
    assert ref["ref"].startswith("re_")

    paths = [(m, u.removeprefix(MOCK)) for m, u, _, _ in rec.sent]
    assert paths == [("POST", "/v1/accounts"), ("POST", "/v1/account_links"), ("GET", f"/v1/accounts/{acct}"),
                     ("POST", "/v1/payment_intents"), ("POST", "/v1/payouts"), ("POST", "/v1/refunds")]
    money_calls = rec.sent[3:]
    assert all(h.get("Stripe-Account") == acct for _, _, _, h in money_calls)  # all on the seller's account
    assert not any("/transfers" in u for _, u, _, _ in rec.sent)  # nothing through the platform balance
    assert rec.sent[0][2]["settings[payouts][schedule][interval]"] == "manual"


def test_stripe_mock_rejects_a_wrong_parameter(stripe):
    """Proof that stripe-mock really validates shapes (so the passing calls above mean something)."""
    s, _ = stripe
    with pytest.raises(StripeError) as err:
        s._req("POST", "/payment_intents", {"amount": 100, "currency": "cad", "not_a_stripe_field": "x"},
               account="acct_123")
    assert err.value.status == 400


def test_webhook_signature_verification(stripe):
    s, _ = stripe
    evt = {"id": "evt_1", "type": "payment_intent.succeeded", "account": "acct_9",
           "data": {"object": {"id": "pi_9", "object": "payment_intent", "metadata": {"deal_id": "deal_9"}}}}
    body, sig = _signed(evt)
    assert s.parse_webhook(body, sig)["type"] == "funded"
    for bad in (_signed(evt, "whsec_other")[1], _signed(evt, ts=int(time.time()) - 3600)[1], "", "t=1"):
        with pytest.raises(ValueError):
            s.parse_webhook(body, bad)
    with pytest.raises(ValueError):  # body changed after signing
        s.parse_webhook(body.replace(b"pi_9", b"pi_8"), sig)


def test_card_deal_end_to_end_through_escrow_with_stripe_mock(db, make_user, client, stripe):
    s, rec = stripe
    providers.set_providers(card=s)
    compliance.set_config()
    try:
        buyer, seller = make_user(), make_user()
        did = escrow_api.create_deal(db, buyer.id, seller.id, "card deal", [{"amount_minor": 2_000}])["id"]
        service.propose(db, did, buyer.id)
        service.sign(db, did, buyer.id)
        service.sign(db, did, seller.id)
        out = service.onboard_seller(db, did, seller.id, "CA", "https://agora.example/r", "https://agora.example/f")
        funding = service.fund(db, did, buyer.id)
        deal = service.get_deal(db, did)
        assert funding["client_secret"] and deal.hold_ref.startswith("pi_")
        # stripe-mock's fixture ids are not tied to our request, so the webhook names the hold we got back
        body, sig = _signed({"id": "evt_f", "type": "payment_intent.succeeded", "account": out["account"],
                             "data": {"object": {"id": deal.hold_ref, "object": "payment_intent",
                                                 "metadata": {"deal_id": did}}}})
        db.commit()
        r = client.post("/v1/escrow/webhooks/card", content=body, headers={"Stripe-Signature": sig})
        assert r.status_code == 200, r.text
        db.expire_all()
        assert service.get_deal(db, did).state == "funded"
        ms = service.milestones(db, did)[0]
        service.deliver(db, did, ms.id, seller.id)
        ms = settlement.approve_release(db, did, ms.id, buyer.id)
        assert ms.state == "released" and ms.payout["ref"].startswith("po_")
        assert rec.sent[-1][1].endswith("/v1/payouts") and rec.sent[-1][3]["Stripe-Account"] == out["account"]
        bad = client.post("/v1/escrow/webhooks/card", content=body, headers={"Stripe-Signature": "t=1,v1=00"})
        assert bad.status_code in (400, 401, 403)
    finally:
        providers.set_providers()


def test_payments_stripe_provider_shapes_on_stripe_mock():
    """The payments module's StripeProvider (group-wallet top-ups) against stripe-mock."""
    with httpx.Client(timeout=20) as c:
        p = StripeProvider(FAKE_KEY, WHSEC, api_base=MOCK, client=c)
        res = p.create_checkout(checkout_id="chk_1", amount_minor=1_500, currency="CAD", description="Top-up",
                                success_url="https://agora.example/ok", cancel_url="https://agora.example/no",
                                metadata={"agora_checkout_id": "chk_1"})
        assert res.provider_ref.startswith("cs_") and res.url.startswith("https://")
        assert p.refund(provider_ref="pi_123", amount_minor=500).startswith("re_")
        assert p.payout(amount_minor=700, currency="CAD", destination="acct_123", memo="vps bill",
                        idempotency_key="po-1").startswith("tr_")
