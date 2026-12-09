"""Audit M14: the Keycloak webhook needs its own secret, an HMAC over timestamp + body, a 5-minute window, and an
optional source allow-list. The shared internal secret alone no longer works."""
from __future__ import annotations

import json
import time

import pytest

from agora.modules.account import webhook

URL = "/v1/account/keycloak/events"
BODY = json.dumps({"type": "LOGIN", "userId": "kc-nobody"}).encode()


def post(client, raw=BODY, headers=None):
    return client.post(URL, content=raw, headers={"Content-Type": "application/json", **(headers or {})})


def test_signed_call_is_accepted(client):
    assert post(client, headers=webhook.sign(BODY)).json() == {"ok": True, "ignored": "LOGIN"}


@pytest.mark.parametrize("make_headers", [
    dict,
    lambda: {"X-Agora-Secret": "dev-secret-change-me"},
    lambda: {"Authorization": "Bearer dev-secret-change-me"},
    lambda: webhook.sign(BODY, secret="wrong"),
    lambda: webhook.sign(BODY, ts=int(time.time()) - 301),
    lambda: webhook.sign(BODY, ts=int(time.time()) + 301),
    lambda: {"X-Agora-Timestamp": "soon", "X-Agora-Signature": "sha256=00"},
])
def test_unsigned_wrong_or_stale_calls_are_refused(client, make_headers):
    assert post(client, headers=make_headers()).status_code == 401


def test_signature_covers_the_body(client):
    other = json.dumps({"type": "DELETE_ACCOUNT", "userId": "kc-victim"}).encode()
    assert post(client, raw=other, headers=webhook.sign(BODY)).status_code == 401


def test_dedicated_secret_replaces_the_internal_one(client, monkeypatch):
    monkeypatch.setenv("AGORA_KEYCLOAK_WEBHOOK_SECRET", "kc-only")
    assert post(client, headers=webhook.sign(BODY, secret="dev-secret-change-me")).status_code == 401
    assert post(client, headers=webhook.sign(BODY, secret="kc-only")).status_code == 200


def test_production_without_a_secret_refuses(monkeypatch):
    from agora.core import config

    class S:
        env, internal_webhook_secret = "production", "real-internal"

    monkeypatch.delenv("AGORA_KEYCLOAK_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(config, "get_settings", lambda: S())
    with pytest.raises(webhook.WebhookAuthError) as exc:
        webhook.verify(BODY, *webhook.sign(BODY, secret="real-internal").values(), "10.0.0.1")
    assert exc.value.status == 503


def test_ip_allow_list(monkeypatch):
    monkeypatch.setenv("AGORA_KEYCLOAK_WEBHOOK_ALLOWED_IPS", "10.1.0.0/16, 192.0.2.5")
    h = webhook.sign(BODY)
    ts, sig = h[webhook.TS_HEADER], h[webhook.SIG_HEADER]
    webhook.verify(BODY, ts, sig, "10.1.2.3")
    webhook.verify(BODY, ts, sig, "192.0.2.5")
    for ip in ("10.2.0.1", None, "garbage"):
        with pytest.raises(webhook.WebhookAuthError) as exc:
            webhook.verify(BODY, ts, sig, ip)
        assert exc.value.status == 403


def test_non_object_body_is_a_400(client):
    raw = b"[1, 2]"
    assert post(client, raw=raw, headers=webhook.sign(raw)).status_code == 400


def test_a_signed_call_cannot_be_replayed(client, db):
    """Review safety #9: within the 5-minute window the same signed call used to be accepted again and again."""
    from agora.modules.account.models import AccountWebhookReplay

    h = webhook.sign(BODY)
    assert post(client, headers=h).status_code == 200
    r = post(client, headers=h)
    assert r.status_code == 409  # before the fix: 200
    fresh = webhook.sign(BODY, ts=int(h[webhook.TS_HEADER]) - 1)  # a different (new) signed call is fine
    assert post(client, headers=fresh).status_code == 200
    assert db.query(AccountWebhookReplay).count() == 2


def test_old_replay_digests_are_purged(db):
    from agora.modules.account.models import AccountWebhookReplay

    t = time.time()
    webhook.remember(db, "1", "sha256=aa", now=t - 3 * webhook.WINDOW_SECONDS)
    webhook.remember(db, "2", "sha256=bb", now=t)
    assert db.query(AccountWebhookReplay).count() == 1
    with pytest.raises(webhook.WebhookAuthError) as e:
        webhook.remember(db, "2", "SHA256=BB ", now=t)
    assert e.value.status == 409
