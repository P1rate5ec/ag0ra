"""Sign-in against a real Keycloak running the repo's realm file. Skipped unless AGORA_LIVE_KEYCLOAK_URL is set
(the live-local harness sets it). No mocks: the token comes from Keycloak's own login form and is verified by
the API with Keycloak's published keys."""
from __future__ import annotations

import os
import secrets

import jwt
import pytest

from agora.core import auth as core_auth
from agora.core.config import get_settings

from .keycloak_helpers import admin_token, browser_login, create_user

KC = os.environ.get("AGORA_LIVE_KEYCLOAK_URL", "")
pytestmark = pytest.mark.skipif(not KC, reason="needs a live Keycloak (scripts/live_local.sh)")
REALM = "agora"


@pytest.fixture
def live_oidc(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "oidc_issuer", f"{KC}/realms/{REALM}")
    monkeypatch.setattr(s, "oidc_jwks_url", None)
    monkeypatch.setattr(s, "dev_auth", False)
    core_auth._jwks_client.cache_clear()  # lru_cached per process; point it at the live Keycloak
    yield
    core_auth._jwks_client.cache_clear()


def _new_person() -> tuple[str, str, str]:
    name = "kc" + secrets.token_hex(4)
    return name, "Pw-" + secrets.token_urlsafe(16), f"{name}@example.org"


def test_real_keycloak_login_reaches_the_api(client, live_oidc):
    client_id = "agora-web"  # agora-mobile has the same scopes and mappers but only an app redirect URI
    user, pw, email = _new_person()
    sub = create_user(KC, REALM, user, pw, email)
    tokens = browser_login(KC, REALM, client_id, user, pw)
    claims = jwt.decode(tokens["access_token"], options={"verify_signature": False})
    assert claims.get("sub") == sub, f"access token has no usable sub claim: {sorted(claims)}"
    assert "agora-api" in (claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]])

    r = client.get("/v1/account/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["email"] == email and me["display_name"] == "Test Person"
    # the same person signing in again maps to the same Agora account
    again = browser_login(KC, REALM, client_id, user, pw)
    r2 = client.get("/v1/account/me", headers={"Authorization": f"Bearer {again['access_token']}"})
    assert r2.json()["user_id"] == me["user_id"]


def test_token_for_another_audience_is_refused(client, live_oidc):
    tok = admin_token(KC)  # master realm admin-cli token: wrong issuer and audience
    assert client.get("/v1/account/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_tampered_token_is_refused(client, live_oidc):
    user, pw, email = _new_person()
    create_user(KC, REALM, user, pw, email)
    tok = browser_login(KC, REALM, "agora-web", user, pw)["access_token"]
    head, body, sig = tok.split(".")
    bad = ".".join([head, body, sig[:-4] + ("AAAA" if not sig.endswith("AAAA") else "BBBB")])
    assert client.get("/v1/account/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
