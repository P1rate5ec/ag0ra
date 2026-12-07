import json
import time

import httpx
import pytest

from agora.modules.payments.providers import WebhookError
from agora.modules.payments.providers.btcpay import BTCPayProvider, decimal_to_minor, minor_to_decimal, sign
from agora.modules.payments.providers.stripe import StripeProvider, compute_signature, verify_signature

SECRET = "whsec_test_not_real"


def _stripe_event(etype="checkout.session.completed", **obj):
    base = {"id": "cs_1", "client_reference_id": "chk1", "amount_total": 1234, "currency": "usd", "payment_status": "paid"}
    return json.dumps({"id": "evt_1", "type": etype, "data": {"object": {**base, **obj}}}).encode()


def test_stripe_signature_valid_and_parsed():
    body = _stripe_event()
    ts = int(time.time())
    header = f"t={ts},v1={compute_signature(SECRET, ts, body)}"
    ev = StripeProvider("sk_test_x", SECRET).parse_webhook(body, {"Stripe-Signature": header})
    assert (ev.kind, ev.checkout_id, ev.amount_minor, ev.currency) == ("paid", "chk1", 1234, "USD")


def test_stripe_signature_rejections():
    body = _stripe_event()
    ts = int(time.time())
    good = compute_signature(SECRET, ts, body)
    with pytest.raises(WebhookError):
        verify_signature(SECRET, body + b" ", f"t={ts},v1={good}")  # tampered body
    with pytest.raises(WebhookError):
        verify_signature("other", body, f"t={ts},v1={good}")
    with pytest.raises(WebhookError):
        verify_signature(SECRET, body, f"t={ts - 1000},v1={compute_signature(SECRET, ts - 1000, body)}")  # stale
    with pytest.raises(WebhookError):
        verify_signature(SECRET, body, "")
    with pytest.raises(WebhookError):
        verify_signature(SECRET, body, "t=abc,v1=00")
    with pytest.raises(WebhookError):
        verify_signature("", body, f"t={ts},v1={good}")
    # multiple v1 values (secret rotation): any match passes
    verify_signature(SECRET, body, f"t={ts},v1=deadbeef,v1={good}")


def test_stripe_unpaid_session_ignored():
    body = _stripe_event(payment_status="unpaid")
    ts = int(time.time())
    ev = StripeProvider("sk", SECRET).parse_webhook(body, {"stripe-signature": f"t={ts},v1={compute_signature(SECRET, ts, body)}"})
    assert ev.kind == "ignored"


def test_stripe_checkout_request_shape_with_mock_transport():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"})

    p = StripeProvider("sk_test_x", SECRET, client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = p.create_checkout(checkout_id="chk1", amount_minor=500, currency="USD", description="top-up",
                            success_url="https://a/s", cancel_url="https://a/c", metadata={"agora_checkout_id": "chk1"})
    assert res.provider_ref == "cs_test_1" and seen["url"].endswith("/v1/checkout/sessions")
    assert "unit_amount%5D=500" in seen["body"] and seen["auth"] == "Bearer sk_test_x"


def test_btcpay_webhook_verification():
    p = BTCPayProvider("https://btcpay.invalid", "key", "store1", SECRET)
    body = json.dumps({"type": "InvoiceSettled", "invoiceId": "inv1", "storeId": "store1",
                       "metadata": {"orderId": "chk9"}, "deliveryId": "d1"}).encode()
    ev = p.parse_webhook(body, {"BTCPay-Sig": sign(SECRET, body)})
    assert (ev.kind, ev.provider_ref, ev.checkout_id) == ("paid", "inv1", "chk9")
    with pytest.raises(WebhookError):
        p.parse_webhook(body, {"BTCPay-Sig": sign("wrong", body)})
    with pytest.raises(WebhookError):
        p.parse_webhook(body, {})
    other = json.dumps({"type": "InvoiceSettled", "invoiceId": "i", "storeId": "evil"}).encode()
    with pytest.raises(WebhookError):
        p.parse_webhook(other, {"BTCPay-Sig": sign(SECRET, other)})


def test_btcpay_invoice_request_shape():
    seen = {}

    def handler(request):
        seen["url"], seen["json"] = str(request.url), json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"id": "inv1", "checkoutLink": "https://btcpay.invalid/i/inv1"})

    p = BTCPayProvider("https://btcpay.invalid/", "key", "store1", SECRET, client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = p.create_checkout(checkout_id="c1", amount_minor=1005, currency="USD", description="d",
                            success_url="https://a/s", cancel_url="https://a/c", metadata={})
    assert res.url.endswith("inv1") and seen["url"] == "https://btcpay.invalid/api/v1/stores/store1/invoices"
    assert seen["json"]["amount"] == "10.05" and seen["auth"] == "token key"


@pytest.mark.parametrize("minor,cur,dec", [(1005, "USD", "10.05"), (1, "USD", "0.01"), (0, "USD", "0.00"),
                                           (123456789, "BTC", "1.23456789"), (5, "JPY", "5"), (-250, "EUR", "-2.50")])
def test_decimal_conversion_roundtrip(minor, cur, dec):
    assert minor_to_decimal(minor, cur) == dec
    assert decimal_to_minor(dec, cur) == minor


def test_decimal_rejects_excess_precision():
    with pytest.raises(ValueError):
        decimal_to_minor("1.005", "USD")
    assert decimal_to_minor("1.50000", "USD") == 150
    with pytest.raises(ValueError):
        decimal_to_minor("abc", "USD")
