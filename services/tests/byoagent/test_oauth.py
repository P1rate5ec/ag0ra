""""Connect your AI": OAuth 2.1 sign-in for MCP clients (DCR, CIMD, PKCE, consent, refresh rotation, revoke)."""
from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlparse

import pytest

from agora.modules.byoagent import cimd
from tests.conftest import auth

CLAUDE_CB = "https://claude.ai/api/mcp/auth_callback"
CIMD_URL = "https://claude.ai/oauth/claude-code-client-metadata"
BASE = "http://localhost:8000"
MCP = f"{BASE}/v1/byoagent/mcp"


@pytest.fixture(autouse=True)
def _fake_cimd():
    docs = {CIMD_URL: {"client_id": CIMD_URL, "client_name": "Claude Code", "token_endpoint_auth_method": "none",
                       "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"]}}
    cimd.set_fetcher(lambda url: docs.get(url))
    yield docs
    cimd.set_fetcher(None)


def pkce() -> tuple[str, str]:
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def register(client, uris=(CLAUDE_CB,), name="Claude"):
    r = client.post("/v1/byoagent/oauth/register", json={"client_name": name, "redirect_uris": list(uris),
                                                          "token_endpoint_auth_method": "none"})
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def authorize(client, client_id, challenge, redirect=CLAUDE_CB, **extra):
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "code_challenge": challenge,
         "code_challenge_method": "S256", "state": "st8", "resource": MCP, **extra}
    return client.get("/v1/byoagent/oauth/authorize", params=q, follow_redirects=False)


def connect(client, owner, client_id=None, redirect=CLAUDE_CB, scopes=None):
    """Full flow: authorize -> consent approve -> code -> tokens."""
    client_id = client_id or register(client)
    verifier, challenge = pkce()
    r = authorize(client, client_id, challenge, redirect)
    assert r.status_code == 302, r.text
    req_id = parse_qs(urlparse(r.headers["location"]).query)["request"][0]
    ok = client.post(f"/v1/byoagent/oauth/requests/{req_id}/approve", json={"scopes": scopes}, headers=auth(owner))
    assert ok.status_code == 200, ok.text
    back = urlparse(ok.json()["redirect_to"])
    qs = parse_qs(back.query)
    assert qs["state"] == ["st8"] and qs["iss"][0].endswith("/v1/byoagent/oauth")
    tok = client.post("/v1/byoagent/oauth/token", data={"grant_type": "authorization_code", "code": qs["code"][0],
                                                        "client_id": client_id, "redirect_uri": redirect,
                                                        "code_verifier": verifier, "resource": MCP})
    assert tok.status_code == 200, tok.text
    return client_id, tok.json(), qs["code"][0], verifier


def mcp(client, token, method="tools/list", params=None):
    return client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                       headers={"Authorization": f"Bearer {token}"})


def test_discovery_and_401_challenge(client):
    r = client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401
    challenge = r.headers["www-authenticate"]
    assert 'resource_metadata="http://localhost:8000/v1/byoagent/oauth/protected-resource"' in challenge and "scope=" in challenge
    prm = client.get("/v1/byoagent/oauth/protected-resource").json()
    assert prm["resource"] == MCP and prm["authorization_servers"] == [f"{BASE}/v1/byoagent/oauth"]
    meta = client.get("/v1/byoagent/oauth/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == prm["authorization_servers"][0]
    assert meta["code_challenge_methods_supported"] == ["S256"] and meta["client_id_metadata_document_supported"] is True
    assert "none" in meta["token_endpoint_auth_methods_supported"] and "offline_access" in meta["scopes_supported"]
    assert client.get("/v1/byoagent/oauth/.well-known/openid-configuration").json() == meta


def test_full_flow_dcr_then_mcp_works(client, make_user):
    owner = make_user()
    _, tok, _, _ = connect(client, owner)
    assert tok["token_type"] == "Bearer" and tok["access_token"].startswith("agt_") and tok["refresh_token"].startswith("rft_")
    assert tok["expires_in"] == 3600 and "groups.post" not in tok["scope"].split()  # posting is opt-in
    names = [t["name"] for t in mcp(client, tok["access_token"]).json()["result"]["tools"]]
    assert "whoami" in names and "search_people" in names and "post_group_message" not in names
    me = mcp(client, tok["access_token"], "tools/call", {"name": "whoami", "arguments": {}}).json()["result"]["structuredContent"]
    assert me["working_for"] == owner.display_name and me["plan"] == "Free"
    conns = client.get("/v1/byoagent/connections", headers=auth(owner)).json()
    assert len(conns) == 1 and conns[0]["app"] == "Claude" and conns[0]["last_used_at"]


def test_reconnect_reuses_agent_and_member_can_narrow_scopes(client, make_user):
    owner = make_user()
    cid, _, _, _ = connect(client, owner)
    _, tok2, _, _ = connect(client, owner, client_id=cid, scopes=["people.search"])
    assert tok2["scope"] == "people.search"
    assert len(client.get("/v1/byoagent/agents", headers=auth(owner)).json()) == 1


def test_code_single_use_pkce_and_client_checks(client, make_user):
    owner = make_user()
    cid, _, code, verifier = connect(client, owner)
    again = client.post("/v1/byoagent/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid,
                                                          "code_verifier": verifier})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    # wrong verifier burns the code
    v, ch = pkce()
    r = authorize(client, cid, ch)
    req_id = parse_qs(urlparse(r.headers["location"]).query)["request"][0]
    code2 = parse_qs(urlparse(client.post(f"/v1/byoagent/oauth/requests/{req_id}/approve", json={},
                                          headers=auth(owner)).json()["redirect_to"]).query)["code"][0]
    bad = client.post("/v1/byoagent/oauth/token", data={"grant_type": "authorization_code", "code": code2, "client_id": cid,
                                                        "code_verifier": "x" * 50})
    assert bad.json()["error"] == "invalid_grant"
    good = client.post("/v1/byoagent/oauth/token", data={"grant_type": "authorization_code", "code": code2, "client_id": cid,
                                                         "code_verifier": v})
    assert good.status_code == 400  # already burned


def test_authorize_rejections(client):
    cid = register(client)
    _, ch = pkce()
    assert authorize(client, "cli_unknown", ch).status_code == 400
    r = authorize(client, cid, ch, redirect="https://evil.example/cb")
    assert r.status_code == 400 and "location" not in r.headers  # never redirect to an unregistered URI
    r = authorize(client, cid, ch, code_challenge_method="plain")
    assert r.status_code == 302 and "error=invalid_request" in r.headers["location"] and "state=st8" in r.headers["location"]
    r = authorize(client, cid, ch, resource="https://other.example/mcp")
    assert "error=invalid_target" in r.headers["location"]
    bad = client.post("/v1/byoagent/oauth/register", json={"redirect_uris": ["http://evil.example/cb"]})
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_redirect_uri"
    secret_client = client.post("/v1/byoagent/oauth/register", json={"redirect_uris": [CLAUDE_CB], "token_endpoint_auth_method": "client_secret_basic"})
    assert secret_client.status_code == 400


def test_cimd_client_and_loopback_any_port(client, make_user):
    owner = make_user()
    _, tok, _, _ = connect(client, owner, client_id=CIMD_URL, redirect="http://localhost:53682/callback")
    assert tok["access_token"].startswith("agt_")
    _, ch = pkce()
    r = authorize(client, CIMD_URL, ch, redirect="http://localhost:9/other")
    assert r.status_code == 400  # path must match
    r = authorize(client, CIMD_URL, ch, redirect="http://127.0.0.1:4000/callback")
    req_id = parse_qs(urlparse(r.headers["location"]).query)["request"][0]
    info = client.get(f"/v1/byoagent/oauth/requests/{req_id}", headers=auth(owner)).json()
    assert info["client_name"] == "Claude Code" and info["loopback"] is True and info["client_host"] == "claude.ai"
    assert authorize(client, "https://unknown.example/meta.json", ch).status_code == 400


def test_consent_requires_adult_human_and_deny(client, make_user):
    minor_flag = make_user(adult_confirmed=False)
    bot = make_user(is_agent=True)
    cid = register(client)
    _, ch = pkce()
    req_id = parse_qs(urlparse(authorize(client, cid, ch).headers["location"]).query)["request"][0]
    assert client.post(f"/v1/byoagent/oauth/requests/{req_id}/approve", json={}, headers=auth(minor_flag)).status_code == 403
    assert client.post(f"/v1/byoagent/oauth/requests/{req_id}/approve", json={}, headers=auth(bot)).status_code == 403
    d = client.post(f"/v1/byoagent/oauth/requests/{req_id}/deny", json={}, headers=auth(make_user())).json()
    assert "error=access_denied" in d["redirect_to"]
    assert client.get(f"/v1/byoagent/oauth/requests/{req_id}", headers=auth(make_user())).status_code == 404


def test_refresh_rotation_reuse_detection_and_revoke(client, make_user):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    r1 = client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert r1.status_code == 200
    new = r1.json()
    assert new["refresh_token"] != tok["refresh_token"] and mcp(client, new["access_token"], "ping").status_code == 200
    replay = client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert replay.json()["error"] == "invalid_grant"
    # replay ended the family: the newest tokens stop working too
    assert mcp(client, new["access_token"], "ping").status_code == 401
    assert client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": new["refresh_token"],
                                                         "client_id": cid}).status_code == 400
    _, tok3, _, _ = connect(client, owner, client_id=cid)
    assert client.post("/v1/byoagent/oauth/revoke", data={"token": tok3["access_token"]}).status_code == 200
    assert mcp(client, tok3["access_token"], "ping").status_code == 401


def test_revoking_the_connection_in_agora_stops_refresh(client, make_user):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    agent_id = client.get("/v1/byoagent/connections", headers=auth(owner)).json()[0]["agent_id"]
    client.delete(f"/v1/byoagent/agents/{agent_id}", headers=auth(owner))
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    r = client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid})
    assert r.json()["error"] == "invalid_grant"
    assert client.get("/v1/byoagent/connections", headers=auth(owner)).json() == []


def test_setup_and_usage(client, make_user):
    owner = make_user()
    s = client.get("/v1/byoagent/setup").json()
    assert s["mcp_url"] == MCP and s["free_for_individuals"] is True
    _, tok, _, _ = connect(client, owner)
    mcp(client, tok["access_token"], "tools/call", {"name": "whoami", "arguments": {}})
    u = client.get("/v1/byoagent/usage", headers=auth(owner)).json()
    assert u["plan"] == "individual" and u["metered"] is False and u["calls"] == 1 and u["by_tool"] == {"whoami": 1}


def test_urls_follow_the_proxy_layout(monkeypatch):
    from agora.core.config import get_settings
    from agora.modules.byoagent import oauth

    monkeypatch.setenv("AGORA_PUBLIC_BASE_URL", "https://api.agora.example")
    get_settings.cache_clear()
    assert oauth.web_url() == "https://app.agora.example"
    monkeypatch.setenv("AGORA_MCP_PUBLIC_URL", "https://api.agora.example/mcp")
    monkeypatch.setenv("AGORA_OAUTH_ISSUER", "https://api.agora.example")
    assert oauth.server_metadata()["token_endpoint"] == "https://api.agora.example/token"
    assert oauth.protected_resource_metadata()["resource"] == "https://api.agora.example/mcp"
    assert "https://api.agora.example/mcp" in oauth.accepted_resources()
    get_settings.cache_clear()
