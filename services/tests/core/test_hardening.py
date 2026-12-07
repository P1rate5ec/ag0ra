from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.core.http import AnonRateLimiter
from tests.conftest import auth


def test_readyz_and_headers(client):
    r = client.get("/readyz")
    assert r.status_code in (200, 503) and r.json()["checks"]["database"] == "ok"
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Request-Id"]
    assert client.get("/healthz", headers={"X-Request-Id": "abc-123"}).headers["X-Request-Id"] == "abc-123"


def test_production_refuses_dev_auth(monkeypatch):
    from agora.main import create_app

    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="DEV_AUTH"):
        create_app()
    get_settings.cache_clear()


def test_dev_token_rejected_in_production_even_if_app_built(client, make_user, monkeypatch):
    u = make_user()
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 200
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 401
    get_settings.cache_clear()


def test_anon_rate_limiter():
    lim = AnonRateLimiter(2)
    assert lim.allow("ip", 0) and lim.allow("ip", 1) and not lim.allow("ip", 2)
    assert lim.allow("ip", 61) and lim.allow("other", 2)


def test_cors_from_settings(monkeypatch):
    from fastapi.testclient import TestClient

    from agora.main import create_app

    monkeypatch.setenv("AGORA_CORS_ORIGINS", "https://app.agora.example")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        r = c.options("/healthz", headers={"Origin": "https://app.agora.example", "Access-Control-Request-Method": "GET"})
        assert r.headers.get("access-control-allow-origin") == "https://app.agora.example"
    get_settings.cache_clear()


def test_banned_user_reaches_appeal_routes_only(client, make_user, db):
    u = make_user(status="banned")
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 403
    assert client.get("/v1/moderation/me/actions", headers=auth(u)).status_code == 200


def test_mastodon_tokens_encrypted_at_rest(db):
    from sqlalchemy import select

    from agora.modules.bridge.models import MastodonToken
    from agora.modules.bridge.token_store import DbTokenStore

    store = DbTokenStore()
    store.set("acct1", "secret-token")
    raw = db.execute(select(MastodonToken.token).where(MastodonToken.account_id == "acct1")).scalar_one()
    assert "secret-token" not in raw and raw.startswith("enc:v1:")
    assert store.get("acct1") == "secret-token"
    db.add(MastodonToken(account_id="legacy", token="plain"))
    db.commit()
    assert store.get("legacy") == "plain"
