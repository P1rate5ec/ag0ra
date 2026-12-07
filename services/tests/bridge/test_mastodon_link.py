"""MastodonBridge feed linking: authorize URL (PKCE) and the code exchange + identity check (LIVE-002)."""
from urllib.parse import parse_qs

import httpx
import pytest

from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore

REDIRECT = "https://api.x.org/v1/account/feed/callback"


def make(handler, store=None, **kw):
    return MastodonBridge("http://mastodon-web:3000", "ADMIN", store or InMemoryTokenStore(), transport=httpx.MockTransport(handler),
                          public_url="https://social.x.org", oauth_client_id="CID", oauth_client_secret="CSECRET", **kw)


def test_authorize_url_uses_public_host_and_pkce():
    url = make(lambda r: httpx.Response(500)).authorize_url("ST", "CH", REDIRECT)
    assert url.startswith("https://social.x.org/oauth/authorize?")
    q = parse_qs(url.split("?", 1)[1])
    assert q == {"client_id": ["CID"], "response_type": ["code"], "redirect_uri": [REDIRECT], "scope": ["read write"],
                 "state": ["ST"], "code_challenge": ["CH"], "code_challenge_method": ["S256"]}


def test_authorize_url_needs_client_id():
    b = MastodonBridge("http://m", "ADMIN", InMemoryTokenStore(), transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(BridgeError):
        b.authorize_url("s", "c", REDIRECT)


def handler(email, calls):
    def h(req):
        calls.append((req.method, req.url.path, req.headers.get("authorization"), req.content.decode()))
        if req.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "UTOK", "scope": "read write"})
        if req.url.path.endswith("verify_credentials"):
            assert req.headers["authorization"] == "Bearer UTOK"
            return httpx.Response(200, json={"id": "77", "username": "ann"})
        if req.url.path == "/api/v1/admin/accounts/77":
            assert req.headers["authorization"] == "Bearer ADMIN"
            return httpx.Response(200, json={"id": "77", "email": email})
        return httpx.Response(200, json={})
    return h


def test_link_account_stores_token_when_email_matches():
    calls, store = [], InMemoryTokenStore()
    out = make(handler("Ann@X.org", calls), store).link_account("CODE", "VER", REDIRECT, expected_email="ann@x.org")
    assert out == {"account_id": "77", "username": "ann", "email": "Ann@X.org", "email_matches": True}
    assert store.get("77") == "UTOK"
    form = parse_qs(calls[0][3])
    assert calls[0][1] == "/oauth/token" and form["code_verifier"] == ["VER"] and form["client_secret"] == ["CSECRET"]
    assert form["grant_type"] == ["authorization_code"] and form["redirect_uri"] == [REDIRECT]


def test_link_account_mismatch_keeps_nothing_and_revokes():
    calls, store = [], InMemoryTokenStore()
    out = make(handler("mallory@x.org", calls), store).link_account("CODE", "VER", REDIRECT, expected_email="ann@x.org")
    assert out["email_matches"] is False and store.get("77") is None
    assert any(c[1] == "/oauth/revoke" and "token=UTOK" in c[3] for c in calls)


def test_link_account_bad_code():
    b = make(lambda r: httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(BridgeError) as e:
        b.link_account("bad", "VER", REDIRECT)
    assert "invalid_grant" in str(e.value) and "VER" not in str(e.value)
