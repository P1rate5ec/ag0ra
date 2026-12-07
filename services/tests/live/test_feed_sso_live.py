"""Feed engine single sign-on and account linking against the real harness (LIVE-002, decided design):
a Keycloak user signs in to the feed engine through Keycloak, the engine creates their account itself, then Agora's
own routes get a per-user token through the engine's OAuth consent (authorization code + PKCE) and act with it.

Skipped unless AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_MASTODON_URL and AGORA_LIVE_MASTODON_ADMIN_TOKEN are set
(scripts/live_local.sh) and the harness feed engine has OIDC on (infra/live-local/compose.yml)."""
from __future__ import annotations

import os
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from agora.core import bridge as core_bridge
from agora.core.config import get_settings
from agora.core.models import User
from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore
from tests.conftest import auth

from .keycloak_helpers import create_user
from .sso_browser import HarnessBrowser, csrf_token, form

KC = os.environ.get("AGORA_LIVE_KEYCLOAK_URL", "")
EDGE = os.environ.get("AGORA_LIVE_MASTODON_URL", "")
ADMIN = os.environ.get("AGORA_LIVE_MASTODON_ADMIN_TOKEN", "")
# The feed engine's public name in the harness (LOCAL_DOMAIN=localhost; the realm's redirect URI is on
# social.localhost). The scripted browser maps both to the edge.
PUBLIC = "https://social.localhost"
pytestmark = pytest.mark.skipif(not (KC and EDGE and ADMIN), reason="needs the live-local harness (scripts/live_local.sh)")
PASSWORD = "pw-test-only-1"


@pytest.fixture(scope="module")
def oidc_on() -> None:
    page = httpx.get(f"{EDGE}/auth/sign_in", timeout=15).text
    if "button-openid_connect" not in page:
        pytest.skip("harness feed engine runs without OIDC (LIVE_LOCAL_MASTODON_OIDC=false)")


@pytest.fixture
def browser():
    b = HarnessBrowser(EDGE)
    yield b
    b.close()


def keycloak_person() -> tuple[str, str]:
    name = f"sso{secrets.token_hex(4)}"
    email = f"{name}@agora-test.example"
    create_user(KC, "agora", name, PASSWORD, email, "Sso", "Tester")
    return name, email


def sso_sign_in(b: HarnessBrowser, start_url: str, username: str, *, stop_at: str | None = None) -> tuple[str, httpx.Response]:
    """From a feed engine page that needs a session: sign-in page -> "Agora" (OIDC) -> Keycloak login form ->
    back to the engine, which creates the account on first sign-in and returns to `start_url`."""
    url, r = b.get(start_url, stop_at=stop_at)
    assert url.endswith("/auth/sign_in"), (url, b.history)
    url, r = b.post(f"{PUBLIC}/auth/auth/openid_connect", {"authenticity_token": csrf_token(r.text)}, stop_at=stop_at)
    assert url.startswith(f"{KC}/realms/agora/protocol/openid-connect/auth"), (url, b.history)
    action, _ = form(r.text, form_id="kc-form-login")
    url, r = b.post(action, {"username": username, "password": PASSWORD}, stop_at=stop_at)
    assert not url.endswith("/auth/sign_in"), "the feed engine rejected the SSO callback: " + " | ".join(b.history[-4:])
    return url, r


def admin_lookup(username: str) -> dict:
    r = httpx.get(f"{EDGE}/api/v1/admin/accounts", params={"username": username, "origin": "local"},
                  headers={"Authorization": f"Bearer {ADMIN}"}, timeout=15)
    r.raise_for_status()
    found = [a for a in r.json() if a["username"] == username]
    return found[0] if found else {}


def test_keycloak_sign_in_creates_the_feed_account(oidc_on, browser):
    username, email = keycloak_person()
    assert not admin_lookup(username)
    url, r = sso_sign_in(browser, f"{PUBLIC}/settings/profile", username)
    assert r.status_code == 200 and urlparse(url).path == "/settings/profile", (url, browser.history)
    acct = admin_lookup(username)
    assert acct, "no feed account after the first SSO sign-in"
    assert acct["email"] == email and acct["confirmed"] and acct["approved"] and not acct["suspended"]


@pytest.fixture(scope="module")
def oauth_app() -> dict[str, str]:
    """Agora's OAuth app on the feed engine (registered once by the operator in production). The harness bootstrap
    prints one; otherwise register one through the API (rate-limited by the engine, so once per module)."""
    cid, secret = os.environ.get("AGORA_LIVE_MASTODON_OAUTH_CLIENT_ID"), os.environ.get("AGORA_LIVE_MASTODON_OAUTH_CLIENT_SECRET")
    if cid and secret:
        return {"client_id": cid, "client_secret": secret}
    r = httpx.post(f"{EDGE}/api/v1/apps", data={"client_name": "Agora (live test)", "scopes": "read write",
                                                "redirect_uris": "http://localhost:8000/v1/account/feed/callback"}, timeout=15)
    r.raise_for_status()
    return r.json()


@pytest.fixture
def agora_app(oauth_app):
    redirect = get_settings().feed_oauth_redirect_uri
    assert redirect == "http://localhost:8000/v1/account/feed/callback"  # what the app above registers
    app = oauth_app
    store = InMemoryTokenStore()
    real = MastodonBridge(EDGE, ADMIN, store, public_url=PUBLIC, oauth_client_id=app["client_id"],
                          oauth_client_secret=app["client_secret"])
    core_bridge.set_bridges(social=real)
    return {"redirect": redirect, "store": store, "bridge": real}


def consent(b: HarnessBrowser, authorize_url: str, username: str, redirect: str) -> dict[str, str]:
    """Signed out: the authorize page sends the member through SSO first, then shows the consent form."""
    url, r = sso_sign_in(b, authorize_url, username, stop_at=redirect)
    if not url.startswith(redirect):
        assert "/oauth/authorize" in url, (url, b.history)
        action, fields = form(r.text, action_contains="/oauth/authorize")
        assert "_method" not in fields  # the approve form, not the deny one
        url, r = b.post(f"{PUBLIC}{action}" if action.startswith("/") else action, fields, stop_at=redirect)
    assert url.startswith(redirect), (url, b.history)
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_agora_links_the_feed_account_and_acts_with_it(oidc_on, browser, agora_app, client, make_user, db):
    username, email = keycloak_person()
    member = make_user("Sso Tester", email=email, mastodon_account_id=None)
    r = client.post("/v1/account/feed/link", headers=auth(member))
    assert r.status_code == 200, r.text
    authorize_url = r.json()["authorize_url"]
    assert authorize_url.startswith(f"{PUBLIC}/oauth/authorize?") and "code_challenge_method=S256" in authorize_url

    back = consent(browser, authorize_url, username, agora_app["redirect"])
    r = client.get("/v1/account/feed/callback", params=back)
    assert r.status_code == 200, r.text
    account_id = r.json()["account_id"]
    db.expire_all()
    assert db.get(User, member.id).mastodon_account_id == account_id
    assert admin_lookup(username)["id"] == account_id
    assert agora_app["store"].get(account_id)  # the member's own token, kept by the bridge

    # Agora acts as the member with that token
    real = agora_app["bridge"]
    sid = real.post_status(account_id, "Hello from Agora via single sign-on", visibility="unlisted")
    assert real.get_status(sid)["account_id"] == account_id
    real.delete_status(sid, account_id)
    assert client.get("/v1/account/me", headers=auth(member)).json()["provisioning"]["mastodon"] == "ok"


def test_linking_someone_elses_feed_account_is_refused(oidc_on, browser, agora_app, client, make_user, db):
    username, _ = keycloak_person()
    member = make_user("Other Person", email=f"other{secrets.token_hex(3)}@agora-test.example", mastodon_account_id=None)
    authorize_url = client.post("/v1/account/feed/link", headers=auth(member)).json()["authorize_url"]
    back = consent(browser, authorize_url, username, agora_app["redirect"])
    r = client.get("/v1/account/feed/callback", params=back)
    assert r.status_code == 409 and r.json()["reason"] == "account_mismatch"
    db.expire_all()
    assert db.get(User, member.id).mastodon_account_id is None
    assert not agora_app["store"]._t  # nothing kept
