import base64
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from agora.core.events import _handlers
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.jobs import all_jobs
from agora.modules.account import webhook
from agora.modules.security import api as sec_api
from agora.modules.security import keycloak, service
from agora.modules.security.models import LoginFingerprint
from agora.modules.security.router import _current_sid
from tests.conftest import auth


@pytest.fixture
def kc():
    fake = keycloak.FakeKeycloakAdmin(seed=False)
    keycloak.set_admin(fake)
    yield fake
    keycloak.set_admin(None)


@pytest.fixture
def member(make_user):
    return make_user("Ada", keycloak_sub="sub-ada", age_checked=True)


def _token_with_sid(sid: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"sid": sid}).encode()).decode().rstrip("=")
    return f"x.{body}.y"


def _notes(db, kind):
    return [e for e in db.execute(select(EventLog).where(EventLog.type == "notify")).scalars()
            if e.payload.get("kind") == kind]


def test_overview_reports_credentials_and_checkup(client, kc, member):
    kc.credentials["sub-ada"] = [{"type": "password", "created": 1_700_000_000_000},
                                 {"type": "otp", "created": 1_700_000_000_000},
                                 {"type": "recovery-authn-codes", "created": 1, "remaining": 2}]
    kc.sessions["sub-ada"] = [{"id": "s1", "start": 1_700_000_000_000, "last_access": 1_700_000_100_000,
                               "clients": ["agora-web", "zulip"]}]
    r = client.get("/v1/security/overview", headers=auth(member))
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["two_factor"] is True and o["passkeys"] == 0 and o["recovery_codes"] is True
    assert o["recovery_codes_left"] == 2 and o["sessions_count"] == 1
    items = {i["key"]: i for i in o["checkup"]}
    assert items["two_factor"]["done"] and not items["passkey"]["done"]
    assert not items["recovery_codes"]["done"] and "2 recovery codes left" in items["recovery_codes"]["title"]
    assert items["password"]["done"]


def test_fresh_member_has_open_checkup(client, kc, member):
    o = client.get("/v1/security/overview", headers=auth(member)).json()
    assert o["two_factor"] is False and o["recovery_codes"] is False
    # login_alerts is open until Agora actually receives Keycloak's sign-in events (third-pass N16; was always "on")
    assert {i["key"] for i in o["checkup"] if not i["done"]} == {"two_factor", "recovery_codes", "passkey", "login_alerts"}


def test_sessions_hide_ips_mark_current_and_end_own_only(client, kc, member, make_user):
    kc.sessions["sub-ada"] = [{"id": "s1", "start": 1_700_000_000_000, "last_access": 1_700_000_100_000,
                               "clients": ["agora-web"]},
                              {"id": "s2", "start": 1_700_000_000_000, "last_access": 1_700_000_200_000,
                               "clients": ["agora-mobile"]}]
    make_user("Bob", keycloak_sub="sub-bob", age_checked=True)
    kc.sessions["sub-bob"] = [{"id": "b1", "start": 1, "last_access": 2, "clients": []}]
    r = client.get("/v1/security/sessions", headers=auth(member))
    items = r.json()["items"]
    assert [s["id"] for s in items] == ["s2", "s1"]  # most recent first
    assert items[0]["device"] == "Agora app" and "ip" not in json.dumps(items).lower()
    assert _current_sid(f"Bearer {_token_with_sid('s1')}") == "s1" and _current_sid("Bearer dev:u1") is None
    assert client.delete("/v1/security/sessions/b1", headers=auth(member)).status_code == 404
    assert kc.sessions["sub-bob"]
    assert client.delete("/v1/security/sessions/s1", headers=auth(member)).json() == {"ended": True}
    assert [s["id"] for s in kc.sessions["sub-ada"]] == ["s2"]
    assert client.post("/v1/security/sign-out-everywhere", headers=auth(member)).json()["ended"] == 1  # N6: the answer also lists what else was revoked
    assert kc.sessions["sub-ada"] == [] and kc.sessions["sub-bob"]


def test_setup_urls_use_kc_action(client, kc, member):
    for method, action in [("totp", "CONFIGURE_TOTP"), ("passkey", "webauthn-register-passwordless"),
                           ("recovery-codes", "CONFIGURE_RECOVERY_AUTHN_CODES"), ("password", "UPDATE_PASSWORD")]:
        r = client.get(f"/v1/security/setup/{method}", headers=auth(member))
        assert r.status_code == 200
        body = r.json()
        assert body["action"] == action and f"kc_action={action}" in body["url"]
        assert body["url"].startswith("http://localhost:8080/realms/agora/protocol/openid-connect/auth?")
        assert "client_id=agora-web" in body["url"]
    assert client.get("/v1/security/setup/sms", headers=auth(member)).status_code == 422


def test_agents_and_unchecked_users_refused(client, kc, make_user):
    agent = make_user("Bot", is_agent=True, age_checked=True)
    assert client.get("/v1/security/overview", headers=auth(agent)).status_code == 403
    kid = make_user("New", adult_confirmed=False)
    assert client.post("/v1/security/sign-out-everywhere", headers=auth(kid)).status_code == 403


def test_unavailable_sign_in_service_is_503(client, member):
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    keycloak.set_admin(keycloak.KeycloakAdmin("http://kc", "agora", "c", "s", transport=httpx.MockTransport(boom)))
    try:
        r = client.get("/v1/security/overview", headers=auth(member))
        assert r.status_code == 503 and "unavailable" in r.json()["detail"]
    finally:
        keycloak.set_admin(None)


def test_real_client_parses_admin_api():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        assert request.headers["Authorization"] == "Bearer t"
        if request.url.path.endswith("/sessions"):
            return httpx.Response(200, json=[{"id": "s", "ipAddress": "1.2.3.4", "username": "ada", "start": 1,
                                              "lastAccess": 2, "clients": {"uuid": "agora-web"}}])
        if request.url.path.endswith("/credentials"):
            return httpx.Response(200, json=[{"type": "recovery-authn-codes", "createdDate": 5,
                                              "credentialData": json.dumps({"remainingCodes": 7, "totalCodes": 12})}])
        return httpx.Response(204)

    k = keycloak.KeycloakAdmin("http://kc/", "agora", "c", "s", transport=httpx.MockTransport(handler))
    assert k.list_sessions("u1") == [{"id": "s", "start": 1, "last_access": 2, "clients": ["agora-web"]}]
    assert k.list_credentials("u1") == [{"type": "recovery-authn-codes", "created": 5, "remaining": 7}]
    k.delete_session("s")
    k.logout_all("u1")
    assert ("DELETE", "/admin/realms/agora/sessions/s") in seen
    assert ("POST", "/admin/realms/agora/users/u1/logout") in seen
    assert sum(1 for m, p in seen if p.endswith("/token")) == 1  # token cached


def test_admin_token_can_come_from_another_realm():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        return httpx.Response(200, json=[])

    k = keycloak.KeycloakAdmin("http://kc", "agora", "c", "s", transport=httpx.MockTransport(handler), token_realm="master")
    assert k.list_sessions("u1") == []
    assert seen == ["/realms/master/protocol/openid-connect/token", "/admin/realms/agora/users/u1/sessions"]


def test_admin_client_deletes_user_and_treats_404_as_done():
    """Audit H4: account erasure deletes the Keycloak identity through the admin API (idempotent)."""
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        seen.append((request.method, request.url.path))
        return httpx.Response(204 if request.url.path.endswith("/u1") else 404)

    k = keycloak.KeycloakAdmin("http://kc", "agora", "c", "s", transport=httpx.MockTransport(handler), token_realm="master")
    k.delete_user("u1")
    k.delete_user("gone")  # already deleted: no error
    assert seen == [("DELETE", "/admin/realms/agora/users/u1"), ("DELETE", "/admin/realms/agora/users/gone")]
    fake = keycloak.FakeKeycloakAdmin()
    fake.list_sessions("x")
    fake.delete_user("x")
    assert "x" in fake.deleted and "x" not in fake.sessions


def _kc_event(client, sub, etype, ua="", ip="203.0.113.7", **details):
    body = {"type": etype, "userId": sub, "ipAddress": ip, "clientId": "agora-web", "time": 1_700_000_000_000,
            "details": {"user_agent": ua, **details}}
    raw = json.dumps(body).encode()
    return client.post("/v1/account/keycloak/events", content=raw,
                       headers={"Content-Type": "application/json", **webhook.sign(raw)})


FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
SAFARI_IOS = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile Safari/604.1"


def test_new_sign_in_alerts_but_not_first_or_repeat(client, db, kc, member):
    assert _kc_event(client, "sub-ada", "LOGIN", FIREFOX).json()["ignored"] == "LOGIN"
    assert _kc_event(client, "sub-ada", "LOGIN", FIREFOX, ip="203.0.113.99").status_code == 200  # same /24
    assert _notes(db, "security.new_login") == []
    _kc_event(client, "sub-ada", "LOGIN", SAFARI_IOS, ip="198.51.100.4")
    notes = _notes(db, "security.new_login")
    assert len(notes) == 1 and notes[0].payload == {"user_id": member.id, "kind": "security.new_login"}
    rows = db.execute(select(LoginFingerprint).where(LoginFingerprint.user_id == member.id)).scalars().all()
    assert sorted(r.label for r in rows) == ["Firefox on Linux", "Safari on iOS"]
    assert all("203.0.113" not in r.fingerprint and "203.0.113" not in r.label for r in rows)
    # nothing persisted from the relayed event carries the IP or the user agent
    stored = [e.payload for e in db.execute(select(EventLog).where(EventLog.type == "account.keycloak_event")).scalars()]
    assert stored and "203.0.113" not in json.dumps(stored) and "Firefox" not in json.dumps(stored)
    devices = client.get("/v1/security/known-devices", headers=auth(member)).json()["items"]
    assert {d["device"] for d in devices} == {"Firefox on Linux", "Safari on iOS"}


def test_alert_body_and_link(db, member):
    service.record_login(db, {"user_id": member.id, "browser": "Firefox", "os": "Linux", "ip_prefix_hash": "a"})
    captured: list[dict] = []

    def grab(_db, payload):
        captured.append(payload)

    _handlers["notify"].append(grab)
    try:
        assert service.record_login(db, {"user_id": member.id, "browser": "Chrome", "os": "Windows",
                                         "ip_prefix_hash": "b"}) is True
    finally:
        _handlers["notify"].remove(grab)
    assert captured[0]["data"]["link"] == "/settings#security"
    assert "Chrome on Windows" in captured[0]["body"] and "wasn't you" in captured[0]["body"]


def test_credential_changes_notify(client, db, kc, member):
    _kc_event(client, "sub-ada", "UPDATE_PASSWORD")
    _kc_event(client, "sub-ada", "REMOVE_CREDENTIAL", credential_type="otp")
    _kc_event(client, "sub-ada", "CODE_TO_TOKEN")
    assert len(_notes(db, "security.credential_changed")) == 2
    assert _kc_event(client, "sub-unknown", "LOGIN").json()["ignored"] == "LOGIN"


def test_prune_job_and_user_deleted(db, member):
    old = utcnow() - timedelta(days=200)
    db.add(LoginFingerprint(user_id=member.id, fingerprint="x", label="old", first_seen=old, last_seen=old))
    db.add(LoginFingerprint(user_id=member.id, fingerprint="y", label="new", first_seen=utcnow(), last_seen=utcnow()))
    db.flush()
    job = {j.name: j for j in all_jobs()}["security.prune_fingerprints"]
    assert job.run(db, utcnow()) == 1
    from agora.core import events

    events.publish(db, "user.deleted", {"user_id": member.id})
    assert db.execute(select(LoginFingerprint)).scalars().all() == []


def test_security_summary_api(db, kc, member):
    s = sec_api.security_summary(db, member.id)
    assert s["available"] is True and s["two_factor"] is False and "recovery_codes" in s["open_items"]


def test_admin_client_sets_and_removes_a_realm_role_idempotently():
    """Third-pass N1: the engine sign-in role. Role representations come from the user's available/assigned lists."""
    assigned: list[dict] = []
    seen: list[tuple[str, str]] = []
    rep = {"id": "r1", "name": "agora-member"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        seen.append((request.method, request.url.path))
        p = request.url.path
        if p.endswith("/users/ghost"):
            return httpx.Response(404)
        if p.endswith("/users/u1"):
            return httpx.Response(200, json={"id": "u1"})
        if p.endswith("/role-mappings/realm/available"):
            return httpx.Response(200, json=[] if assigned else [rep, {"id": "x", "name": "other"}])
        if p.endswith("/role-mappings/realm") and request.method == "GET":
            return httpx.Response(200, json=list(assigned))
        if request.method == "POST":
            assigned[:] = json.loads(request.content)
            return httpx.Response(204)
        if request.method == "DELETE":
            assert json.loads(request.content) == [rep]
            assigned.clear()
            return httpx.Response(204)
        return httpx.Response(500)

    k = keycloak.KeycloakAdmin("http://kc", "agora", "c", "s", transport=httpx.MockTransport(handler))
    assert k.set_realm_role("u1", "agora-member", True) is True and assigned == [rep]
    assert k.set_realm_role("u1", "agora-member", True) is False  # already there
    assert k.has_realm_role("u1", "agora-member")
    assert k.set_realm_role("u1", "agora-member", False) is True and assigned == []
    assert k.set_realm_role("u1", "agora-member", False) is False
    assert k.set_realm_role("ghost", "agora-member", True) is False  # deleted identity: nothing to do


def test_admin_client_reports_a_missing_role_instead_of_silently_granting_nothing():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        if request.url.path.endswith("/users/u1"):
            return httpx.Response(200, json={"id": "u1"})
        return httpx.Response(200, json=[])

    k = keycloak.KeycloakAdmin("http://kc", "agora", "c", "s", transport=httpx.MockTransport(handler))
    with pytest.raises(keycloak.KeycloakUnavailable):
        k.set_realm_role("u1", "agora-member", True)
