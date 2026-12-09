"""Feed engine linking (LIVE-002): authorize URL with user-bound state + PKCE, then the callback stores the link."""
import base64
import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select

from agora.core import events
from agora.core.config import get_settings
from agora.core.models import User
from agora.modules.account.models import AccountFeedLink, AccountProvisioning
from tests.conftest import auth


def unlinked(make_user, **kw):
    return make_user(mastodon_account_id=None, **kw)


def start(client, user) -> dict[str, str]:
    r = client.post("/v1/account/feed/link", headers=auth(user))
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["authorize_url"]).query)
    return {k: v[0] for k, v in q.items()}


def test_new_user_feed_is_not_linked(client, db, chat, social):
    u = User(display_name="Ann", email="ann@x.org", status="active", age_checked=True)  # third-pass N5: provisioning follows the age check
    db.add(u)
    db.flush()
    events.publish(db, "user.created", {"user_id": u.id})
    db.commit()
    me = client.get("/v1/account/me", headers=auth(u)).json()
    assert me["provisioning"] == {"zulip": "ok", "mastodon": "not_linked"} and me["mastodon_account_id"] is None
    assert client.get("/v1/account/feed/link", headers=auth(u)).json() == {"linked": False, "account_id": None, "status": "not_linked"}
    assert not social.called("create_account")


def test_link_round_trip_with_pkce(client, db, make_user, social):
    u = unlinked(make_user)
    q = start(client, u)
    assert q["code_challenge_method"] == "S256" and q["redirect_uri"] == get_settings().feed_oauth_redirect_uri
    assert q["redirect_uri"].endswith("/v1/account/feed/callback")
    social.link_identities["c1"] = {"email": u.email.upper(), "account_id": "1001"}
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c1"})
    assert r.status_code == 200 and r.json() == {"linked": True, "account_id": "1001"}
    (code, verifier, redirect), kw = social.called("link_account")[0]
    assert code == "c1" and kw["expected_email"] == u.email and redirect == q["redirect_uri"]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
    db.expire_all()
    assert db.get(User, u.id).mastodon_account_id == "1001"
    prov = db.execute(select(AccountProvisioning).where(AccountProvisioning.user_id == u.id)).scalar_one()
    assert prov.mastodon_status == "ok"
    assert client.get("/v1/account/feed/link", headers=auth(u)).json()["linked"] is True
    # state is single use
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c1"})
    assert r.status_code == 400 and r.json()["reason"] == "invalid_state"


def test_verifier_is_sealed_at_rest(client, db, make_user):
    u = unlinked(make_user)
    start(client, u)
    row = db.execute(select(AccountFeedLink)).scalar_one()
    assert row.code_verifier.startswith("enc:v1:") and row.user_id == u.id


def test_someone_elses_account_is_refused(client, db, make_user, social):
    u = unlinked(make_user)
    q = start(client, u)
    social.link_identities["c2"] = {"email": "someone.else@example.org"}
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c2"})
    assert r.status_code == 409 and r.json()["reason"] == "account_mismatch"
    db.expire_all()
    assert db.get(User, u.id).mastodon_account_id is None


def test_account_linked_to_another_member_is_refused(client, db, make_user, social):
    other = make_user(mastodon_account_id="2002")
    u = unlinked(make_user)
    q = start(client, u)
    social.link_identities["c3"] = {"email": u.email, "account_id": "2002"}
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c3"})
    assert r.status_code == 409 and r.json()["reason"] == "already_linked"
    assert other.id


def test_denied_bad_and_expired_states(client, db, make_user, social):
    u = unlinked(make_user)
    assert client.get("/v1/account/feed/callback", params={"state": "nope", "code": "x"}).json()["reason"] == "invalid_state"
    q = start(client, u)
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "error": "access_denied"})
    assert r.json() == {"linked": False, "reason": "denied"}
    q = start(client, u)
    row = db.execute(select(AccountFeedLink).where(AccountFeedLink.state == q["state"])).scalar_one()
    row.expires_at = row.expires_at - timedelta(hours=1)
    db.commit()
    social.link_identities["c4"] = {"email": u.email}
    assert client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c4"}).json()["reason"] == "expired"
    assert not social.called("link_account")
    q = start(client, u)
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "unknown-code"})
    assert r.status_code == 502 and r.json()["reason"] == "exchange_failed"


def test_redirects_to_web_page_when_configured(client, make_user, social, monkeypatch):
    monkeypatch.setenv("AGORA_FEED_LINK_DONE_URL", "https://app.example/settings")
    get_settings.cache_clear()
    u = unlinked(make_user)
    q = start(client, u)
    social.link_identities["c5"] = {"email": u.email}
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c5"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "https://app.example/settings?feed=linked"
    r = client.get("/v1/account/feed/callback", params={"state": q["state"], "code": "c5"}, follow_redirects=False)
    assert r.headers["location"] == "https://app.example/settings?feed=error&reason=invalid_state"


def test_agents_and_banned_cannot_start(client, make_user):
    banned = unlinked(make_user, status="banned")
    assert client.post("/v1/account/feed/link", headers=auth(banned)).status_code == 403
    agent = unlinked(make_user, is_agent=True)
    assert client.post("/v1/account/feed/link", headers=auth(agent)).status_code == 403
