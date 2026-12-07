"""Drive a real Keycloak like a browser would: admin user creation, then the authorization-code + PKCE flow."""
from __future__ import annotations

import base64
import hashlib
import html
import re
import secrets
from urllib.parse import parse_qs, urlparse

import httpx

REDIRECT = "http://localhost:3000/callback"


def admin_token(base: str, user: str = "admin", password: str = "admin-test-only") -> str:
    r = httpx.post(f"{base}/realms/master/protocol/openid-connect/token",
                   data={"grant_type": "password", "client_id": "admin-cli", "username": user, "password": password})
    r.raise_for_status()
    return r.json()["access_token"]


def create_user(base: str, realm: str, username: str, password: str, email: str, first: str = "Test",
                last: str = "Person") -> str:
    tok = admin_token(base)
    h = {"Authorization": f"Bearer {tok}"}
    body = {"username": username, "email": email, "emailVerified": True, "enabled": True, "firstName": first,
            "lastName": last, "credentials": [{"type": "password", "value": password, "temporary": False}]}
    r = httpx.post(f"{base}/admin/realms/{realm}/users", json=body, headers=h)
    assert r.status_code in (201, 409), r.text
    found = httpx.get(f"{base}/admin/realms/{realm}/users", params={"username": username, "exact": "true"}, headers=h)
    return found.json()[0]["id"]


def _cookies(resp: httpx.Response, jar: dict[str, str]) -> dict[str, str]:
    """Keep cookies the way a browser does on http://localhost, where Secure cookies are still sent (httpx drops
    them on plain http)."""
    for raw in resp.headers.get_list("set-cookie"):
        name, _, rest = raw.partition("=")
        jar[name.strip()] = rest.split(";", 1)[0]
    return jar


def browser_login(base: str, realm: str, client_id: str, username: str, password: str) -> dict:
    """Authorization code + PKCE (S256), filling Keycloak's login form. Returns the token response."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    jar: dict[str, str] = {}

    def hdr() -> dict[str, str]:
        return {"Cookie": "; ".join(f"{k}={v}" for k, v in jar.items())}

    with httpx.Client(follow_redirects=False) as c:
        r = c.get(f"{base}/realms/{realm}/protocol/openid-connect/auth", params={
            "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": "openid",
            "code_challenge": challenge, "code_challenge_method": "S256", "state": secrets.token_hex(8)})
        assert r.status_code == 200, (r.status_code, r.text[:500])
        _cookies(r, jar)
        m = re.search(r'<form[^>]+id="kc-form-login"[^>]+action="([^"]+)"', r.text)
        assert m, r.text[:2000]
        r = c.post(html.unescape(m.group(1)), data={"username": username, "password": password}, headers=hdr())
        assert r.status_code == 302, (r.status_code, r.text[:1500])
        loc = r.headers["location"]
        code = parse_qs(urlparse(loc).query).get("code", [None])[0]
        assert code, loc
        t = c.post(f"{base}/realms/{realm}/protocol/openid-connect/token", data={
            "grant_type": "authorization_code", "client_id": client_id, "code": code, "redirect_uri": REDIRECT,
            "code_verifier": verifier})
        t.raise_for_status()
        return t.json()
