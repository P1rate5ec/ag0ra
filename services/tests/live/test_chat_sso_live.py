"""Chat engine single sign-on against the real harness: ONE Agora account (Keycloak) signs in to the chat engine
(docker-zulip 11.6) through its "Agora" OIDC button, the way the feed engine does (test_feed_sso_live.py).

Agora pre-creates every member's chat user with the same e-mail (account provisioning), and the engine's IdP setting
has auto_signup off, so the SSO sign-in only ever lands on an existing chat user. A Keycloak user with no chat user
gets the engine's "you need an invitation" sign-up page (the harness organization has invite_required on) and no
account is created.

Skipped unless AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_ZULIP_URL, AGORA_LIVE_ZULIP_BOT_EMAIL and AGORA_LIVE_ZULIP_BOT_KEY are
set (scripts/live_local.sh) and the harness chat engine has OIDC on (infra/live-local/compose.yml)."""
from __future__ import annotations

import os
import secrets
from urllib.parse import urlparse

import httpx
import pytest

from agora.core import bridge as core_bridge
from agora.core.models import User
from agora.modules.account import api as account_api
from agora.modules.bridge.zulip_client import ZulipBridge

from .keycloak_helpers import create_user
from .sso_browser import HarnessBrowser, form

KC = os.environ.get("AGORA_LIVE_KEYCLOAK_URL", "")
EDGE = os.environ.get("AGORA_LIVE_ZULIP_URL", "")
BOT = (os.environ.get("AGORA_LIVE_ZULIP_BOT_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_BOT_KEY", ""))
ADMIN = (os.environ.get("AGORA_LIVE_ZULIP_ADMIN_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_ADMIN_KEY", ""))
# The chat engine's public name in the harness: chat.<AGORA_DOMAIN> with AGORA_DOMAIN=localhost, which is what the
# realm's "zulip" client registers (https://chat.localhost/complete/oidc/). The scripted browser maps it to the edge.
PUBLIC = "https://chat.localhost"
pytestmark = pytest.mark.skipif(not (KC and EDGE and all(BOT)), reason="needs the live-local harness (scripts/live_local.sh)")
PASSWORD = "pw-test-only-1"


@pytest.fixture(scope="module")
def oidc_on() -> dict:
    settings = httpx.get(f"{EDGE}/api/v1/server_settings", timeout=15).json()
    methods = {m["name"]: m for m in settings.get("external_authentication_methods", [])}
    if "oidc:oidc" not in methods:
        pytest.skip("harness chat engine runs without OIDC")
    return methods["oidc:oidc"]


@pytest.fixture
def browser():
    b = HarnessBrowser(EDGE, mapped_hosts=("chat.localhost",))
    yield b
    b.close()


@pytest.fixture
def real_chat() -> ZulipBridge:
    real = ZulipBridge(EDGE, *BOT, admin_auth=ADMIN)
    core_bridge.set_bridges(chat=real)  # Agora's provisioning talks to the real engine in this test
    return real


def keycloak_person() -> tuple[str, str]:
    name = f"chatsso{secrets.token_hex(4)}"
    email = f"{name}@agora-test.example"
    create_user(KC, "agora", name, PASSWORD, email, "Chat", "Tester")
    return name, email


def sso_sign_in(b: HarnessBrowser, username: str, start: str = "/accounts/login/social/oidc") -> tuple[str, httpx.Response]:
    """The engine's "Log in with Agora" link -> Keycloak (login form, unless Keycloak already has a session) ->
    /complete/oidc/ -> back on the engine."""
    mark = len(b.history)
    url, r = b.get(f"{PUBLIC}{start}")
    auth = [h for h in b.history[mark:] if h.startswith(f"GET {KC}/realms/agora/protocol/openid-connect/auth")]
    assert auth and "redirect_uri=https://chat.localhost/complete/oidc/" in auth[0], b.history[mark:]
    if url.startswith(f"{KC}/"):  # no Keycloak session yet: fill the login form
        action, _ = form(r.text, form_id="kc-form-login")
        url, r = b.post(action, {"username": username, "password": PASSWORD})
    assert any(h.startswith(f"GET {PUBLIC}/complete/oidc/?") for h in b.history[mark:]), b.history[mark:]
    assert r.status_code < 500, (url, r.status_code, b.history[-4:])
    return url, r


def session_me(b: HarnessBrowser) -> httpx.Response:
    """GET /json/users/me with only the browser's session cookie (no API key)."""
    _, r = b.get(f"{PUBLIC}/json/users/me")
    return r


def test_login_button_says_agora(oidc_on):
    assert oidc_on["display_name"] == "Agora"
    page = httpx.get(f"{EDGE}/login/", timeout=15).text
    assert "/accounts/login/social/oidc" in page and "Agora" in page


def test_agora_member_signs_in_to_chat_with_keycloak(oidc_on, browser, real_chat, make_user, db):
    username, email = keycloak_person()
    member = make_user("Chat Tester", email=email, zulip_user_id=None)
    account_api.provision_user(db, member.id)  # Agora pre-creates the chat user with the same e-mail
    db.commit()
    db.expire_all()
    chat_id = db.get(User, member.id).zulip_user_id
    assert chat_id and real_chat._call("GET", f"/users/{chat_id}")["user"]["delivery_email"] == email

    assert session_me(browser).status_code == 401  # signed out before

    url, r = sso_sign_in(browser, username)
    assert r.status_code == 200 and urlparse(url).path in ("", "/"), (url, browser.history)  # the web app
    assert "__Host-sessionid" in browser.jars["edge"], browser.jars
    me = session_me(browser)
    assert me.status_code == 200, me.text[:300]
    body = me.json()
    assert str(body["user_id"]) == chat_id and body["delivery_email"] == email and not body["is_bot"]


def test_keycloak_user_without_chat_user_gets_no_account(oidc_on, browser, real_chat):
    """Policy: auto_signup off and the organization needs an invitation, so the engine shows its sign-up page
    ("You need an invitation") and creates nothing; also when the member presses "Sign up with Agora"."""
    username, email = keycloak_person()
    for start in ("/accounts/login/social/oidc", "/accounts/register/social/oidc"):
        url, r = sso_sign_in(browser, username, start)
        assert r.status_code == 200 and "/accounts/login/subdomain/" in url, (url, browser.history)
        assert "You need an invitation to join this organization" in r.text
        assert session_me(browser).status_code == 401
        found = real_chat._call("GET", f"/users/{email}", ok_codes=(400, 404))
        assert found.get("result") != "success", found
