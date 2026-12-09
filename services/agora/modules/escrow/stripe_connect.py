"""Stripe Connect adapter for "payment on acceptance" (cards). Deal money never touches Agora's balance.

Flow (COMPLIANCE.md design rule):
- Onboarding: the seller gets a connected account whose payouts are on a MANUAL schedule
  (`settings[payouts][schedule][interval]=manual`), plus a Stripe-hosted onboarding link (Stripe does KYC).
- Funding: a DIRECT charge. The PaymentIntent is created ON the seller's connected account
  (`Stripe-Account: acct_...` header), so the money lands in the seller's own Stripe balance. No
  `application_fee_amount`, no transfer, no platform balance: Agora's fee is invoiced separately.
- Release: a Payout on the seller's account (again with `Stripe-Account`) from the seller's balance to the
  seller's bank. Agora controls only WHEN this happens.
- Refund: a Refund of the PaymentIntent on the seller's account, back to the buyer's card.
- Webhooks: `Stripe-Signature` (t=, v1= HMAC-SHA256 over "t.body", 5-minute tolerance), Connect events carry
  the connected account id in `account`.

Request shapes were run against stripe-mock (Stripe's official OpenAPI-driven mock, no account, no key):
`tests/live/test_stripe_mock_live.py`. NOT run against Stripe itself: Stripe must approve this exact flow in
writing first ("Escrow services" is a restricted business), and the controller settings below (who pays
Stripe fees, who carries negative balances) are a business/legal decision (docs/NEEDS_HUMAN.md).

`transport(method, url, form, headers) -> dict` is injected; there is no default so nothing calls Stripe by
accident. `httpx_transport()` builds one for an explicitly given base URL and test key.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

import httpx

Transport = Callable[[str, str, dict[str, Any], dict[str, str]], dict]
TOLERANCE_SECONDS = 300
MAX_LOOKUP_PAGES = 20
EVENT_KINDS = {"payment_intent.succeeded": "funded", "charge.refunded": "refunded", "payout.paid": "released",
               "payout.failed": "release_failed", "payout.canceled": "release_failed",
               "payout.updated": "payout_updated", "refund.updated": "refund_updated",
               "refund.failed": "refund_updated", "charge.refund.updated": "refund_updated",
               "payment_intent.payment_failed": "funding_failed"}
PAYOUT_STATUS = {"paid": "paid", "pending": "pending", "in_transit": "pending", "failed": "failed",
                 "canceled": "failed"}
REFUND_STATUS = {"succeeded": "paid", "pending": "pending", "requires_action": "pending", "failed": "failed",
                 "canceled": "failed"}


class StripeError(RuntimeError):
    def __init__(self, status: int, body: dict) -> None:
        err = body.get("error") or {}
        super().__init__(f"stripe {status}: {err.get('type', '')} {err.get('message', '')}".strip())
        self.status, self.body = status, body


def httpx_transport(api_key: str, client: httpx.Client | None = None) -> Transport:
    """A transport for an EXPLICIT key (tests: stripe-mock with a fake sk_test_ key). Never a default."""
    c = client or httpx.Client(timeout=20)

    def send(method: str, url: str, form: dict[str, Any], headers: dict[str, str]) -> dict:
        params = {k: str(v) for k, v in form.items()}
        body = {"params": params} if method == "GET" else {"data": params}  # GET: query string (list filters)
        r = c.request(method, url, headers={"Authorization": f"Bearer {api_key}", **headers}, **body)
        body = r.json() if r.content else {}
        if r.status_code >= 400:
            raise StripeError(r.status_code, body)
        return body

    return send


def compute_signature(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, header: str, now: float | None = None,
                     tolerance: int = TOLERANCE_SECONDS) -> None:
    """Raise ValueError unless one v1 signature matches and the timestamp is fresh (replay protection)."""
    if not secret:
        raise ValueError("webhook secret not configured")
    ts, sigs = None, []
    for part in (header or "").split(","):
        k, _, v = part.strip().partition("=")
        if k == "t" and v.isdigit():
            ts = int(v)
        elif k == "v1":
            sigs.append(v)
    if ts is None or not sigs:
        raise ValueError("malformed Stripe-Signature")
    expected = compute_signature(secret, ts, body)
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise ValueError("bad webhook signature")
    if abs((time.time() if now is None else now) - ts) > tolerance:
        raise ValueError("stale webhook")


class StripeConnectEscrow:
    name = "stripe_connect"

    def __init__(self, transport: Transport, webhook_secret: str = "", api_base: str = "https://api.stripe.com",
                 api_key_ref: str = "kms://stripe/secret") -> None:
        self._t = transport
        self._webhook_secret = webhook_secret
        self.api = api_base.rstrip("/") + "/v1"
        self.api_key_ref = api_key_ref  # a reference resolved by the transport's owner, never the key itself

    def _req(self, method: str, path: str, form: dict[str, Any], idem: str | None = None,
             account: str | None = None) -> dict:
        headers: dict[str, str] = {}
        if idem:
            headers["Idempotency-Key"] = idem
        if account:
            headers["Stripe-Account"] = account
        return self._t(method, f"{self.api}{path}", form, headers)

    @staticmethod
    def _need_account(account: str | None) -> str:
        if not account or not account.startswith("acct_"):
            raise ValueError("the seller has no connected payment account yet")
        return account

    # --- onboarding ---------------------------------------------------------------------------------
    def onboard_seller(self, user_id: str, email: str | None, country: str, return_url: str,
                       refresh_url: str, idempotency_key: str, account: str | None = None) -> dict:
        """Create (once) the seller's connected account with manual payouts, and a hosted onboarding link."""
        if not account:
            form = {"country": country.upper(), "metadata[agora_user_id]": user_id,
                    "controller[stripe_dashboard][type]": "express",
                    "controller[fees][payer]": "application",
                    "controller[losses][payments]": "application",
                    "controller[requirement_collection]": "stripe",
                    "capabilities[card_payments][requested]": "true",
                    "capabilities[transfers][requested]": "true",
                    "settings[payouts][schedule][interval]": "manual"}
            if email:
                form["email"] = email
            account = self._req("POST", "/accounts", form, idempotency_key)["id"]
        link = self._req("POST", "/account_links", {"account": account, "type": "account_onboarding",
                                                    "return_url": return_url, "refresh_url": refresh_url})
        return {"account": account, "onboarding_url": link.get("url")}

    def account_status(self, account: str) -> dict:
        a = self._req("GET", f"/accounts/{self._need_account(account)}", {})
        payouts = ((a.get("settings") or {}).get("payouts") or {}).get("schedule") or {}
        return {"account": a.get("id"), "charges_enabled": bool(a.get("charges_enabled")),
                "payouts_enabled": bool(a.get("payouts_enabled")), "payout_interval": payouts.get("interval")}

    # --- CardEscrowProvider -------------------------------------------------------------------------
    def create_hold(self, deal_id: str, amount_minor: int, currency: str, idempotency_key: str,
                    seller_account: str | None = None) -> dict:
        acct = self._need_account(seller_account)
        r = self._req("POST", "/payment_intents", {
            "amount": amount_minor, "currency": currency.lower(), "metadata[deal_id]": deal_id,
            "automatic_payment_methods[enabled]": "true", "description": f"Agora deal {deal_id}"},
            idempotency_key, account=acct)
        return {"ref": r.get("id"), "client_secret": r.get("client_secret"), "status": r.get("status"),
                "account": acct}

    def release(self, hold_ref: str, seller_account: str, amount_minor: int, fee_minor: int,
                idempotency_key: str, currency: str = "usd") -> dict:
        """Pay the seller's share out of the seller's own balance. `fee_minor` is NOT deducted here: Agora's
        fee is invoiced separately and returned as `fee_to_invoice`."""
        acct = self._need_account(seller_account)
        r = self._req("POST", "/payouts", {"amount": amount_minor, "currency": currency.lower(),
                                           "metadata[hold_ref]": hold_ref, "metadata[agora_key]": idempotency_key,
                                           "description": f"Agora release {hold_ref}"[:200]},
                      idempotency_key, account=acct)
        # Kimi C4: creating a payout is NOT paying it. `status` is paid only when Stripe says the payout is paid;
        # pending/in_transit stay pending until a payout.paid webhook or a status poll confirms it.
        return {"ref": r.get("id"), "status": PAYOUT_STATUS.get(str(r.get("status")), "pending") if r.get("id")
                else "failed", "payout_status": r.get("status"), "fee_to_invoice": fee_minor}

    def payout_status(self, ref: str, seller_account: str | None) -> dict:
        r = self._req("GET", f"/payouts/{ref}", {}, account=self._need_account(seller_account))
        return {"ref": r.get("id"), "status": r.get("status"), "amount_minor": r.get("amount"),
                "currency": (r.get("currency") or "").upper() or None}

    def refund_status(self, ref: str, seller_account: str | None) -> dict:
        r = self._req("GET", f"/refunds/{ref}", {}, account=self._need_account(seller_account))
        return {"ref": r.get("id"), "status": r.get("status"), "amount_minor": r.get("amount"),
                "currency": (r.get("currency") or "").upper() or None}

    def refund(self, hold_ref: str, amount_minor: int, idempotency_key: str,
               seller_account: str | None = None) -> dict:
        acct = self._need_account(seller_account)
        r = self._req("POST", "/refunds", {"payment_intent": hold_ref, "amount": amount_minor,
                                           "metadata[agora_key]": idempotency_key},
                      idempotency_key, account=acct)
        return {"ref": r.get("id"), "status": REFUND_STATUS.get(str(r.get("status")), "pending"),
                "refund_status": r.get("status")}

    def find_by_key(self, op: str, idempotency_key: str, *, hold_ref: str, seller_account: str | None,
                    since: Any = None) -> dict | None:
        """The payout/refund this server key created, found with Stripe's LIST API filtered by our metadata
        (`metadata[agora_key]`, set on every payout/refund we create; payouts cannot be searched by metadata).
        Payouts: the connected account's payouts created since `since` (paged). Refunds: the payment intent's
        refunds. Used after an interrupted send, so a retry past Stripe's 24-hour idempotency window never pays
        twice. Request shape NOT run against Stripe or stripe-mock (unit-tested with a recorded transport)."""
        acct = self._need_account(seller_account)
        path = "/refunds" if op == "refund" else "/payouts"
        form: dict[str, Any] = {"limit": 100}
        if op == "refund":
            form["payment_intent"] = hold_ref
        elif since is not None:
            form["created[gte]"] = int(since.timestamp())
        for _page in range(MAX_LOOKUP_PAGES):
            page = self._req("GET", path, form, account=acct)
            items = page.get("data") or []
            for obj in items:
                if (obj.get("metadata") or {}).get("agora_key") == idempotency_key:
                    raw = obj.get("status")
                    table = REFUND_STATUS if op == "refund" else PAYOUT_STATUS
                    out = {"ref": obj.get("id"), "status": table.get(str(raw), "pending")}
                    out["refund_status" if op == "refund" else "payout_status"] = raw
                    return out
            if not page.get("has_more") or not items:
                return None
            form = {**form, "starting_after": items[-1].get("id")}
        raise LookupError("too many partner objects to search; staff must check this payout by hand")

    def parse_webhook(self, body: bytes, signature: str) -> dict:
        verify_signature(self._webhook_secret, body, signature)
        try:
            evt = json.loads(body)
            obj = evt.get("data", {}).get("object", {})
        except (ValueError, AttributeError) as exc:
            raise ValueError("bad webhook body") from exc
        kind = EVENT_KINDS.get(evt.get("type"), evt.get("type"))
        if evt.get("type") == "account.updated" and obj.get("charges_enabled") and obj.get("payouts_enabled"):
            kind = "account_ready"
        hold = obj.get("payment_intent") if obj.get("object") == "charge" else obj.get("id")
        if obj.get("object") == "payout":
            hold = (obj.get("metadata") or {}).get("hold_ref")
        # Kimi H11/C4: the partner object's own amount, currency and status travel with the event; escrow checks
        # them against the deal (funding) or the planned payout/refund. A payment intent reports amount_received.
        kind_of = obj.get("object")
        amount = obj.get("amount_received") if kind_of == "payment_intent" else obj.get("amount")
        return {"type": kind, "hold_ref": hold, "deal_id": (obj.get("metadata") or {}).get("deal_id"),
                "account": evt.get("account"), "event_id": evt.get("id"),
                "object_id": obj.get("id") if kind_of in ("payout", "refund") else None,
                "status": obj.get("status"), "amount_minor": amount,
                "currency": (obj.get("currency") or "").upper() or None}
