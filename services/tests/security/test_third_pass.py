"""Third-pass audit regressions: N6 ("sign out everywhere" leaves credentials alive) and N16 (sign-in alerts that
could not fire). Each failed before the fix and passes after; failure injection where there are side effects."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.core.sideeffects import SideEffect
from agora.modules.byoagent.models import ByoToken
from agora.modules.notifications import service as notif
from agora.modules.notifications.models import PushDevice
from agora.modules.security import eventfeed, keycloak, signout
from agora.modules.security.models import KeycloakEventFeed
from tests.byoagent.test_byoagent import mk, rpc
from tests.conftest import auth


@pytest.fixture
def kc(monkeypatch):
    fake = keycloak.FakeKeycloakAdmin(seed=False)
    keycloak.set_admin(fake)
    yield fake
    keycloak.set_admin(None)


@pytest.fixture
def member(make_user):
    return make_user("Ada", keycloak_sub="sub-ada")


# ---- N6 ----------------------------------------------------------------------------------------------------------
def test_sign_out_everywhere_revokes_every_credential(client, db, kc, member, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # revokes byoagent tokens: needs that (non-core) module on
    kc.sessions["sub-ada"] = [{"id": "s1", "start": 1, "last_access": 2, "clients": ["agora-web"]}]
    _a, t = mk(client, member)
    assert rpc(client, t["token"], "tools/list").status_code == 200
    notif.register_device(db, member.id, "android", "push-token-1")
    db.commit()
    r = client.post("/v1/security/sign-out-everywhere", headers=auth(member))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ended"] == 1 and out["sign_in"] == "queued"
    assert out["revoked"]["agent_tokens"] == 1 and out["revoked"]["push_devices"] == 1
    # Before the fix all three survived: the Keycloak logout is the only thing that happened.
    assert kc.sessions["sub-ada"] == []  # the outbox ran right after commit
    assert rpc(client, t["token"], "tools/list").status_code == 401
    db.expire_all()
    assert db.scalar(select(PushDevice).where(PushDevice.user_id == member.id)) is None
    assert db.scalar(select(ByoToken.revoked_at).where(ByoToken.owner_id == member.id)) is not None
    # Engines without an admin "end this member's sessions" call are reported, never claimed.
    assert out["chat"] == "not_supported" and out["feed"] == "not_supported"


def test_sign_out_everywhere_survives_a_keycloak_outage(client, db, kc, member, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # revokes byoagent tokens: needs that (non-core) module on
    def down(*_a, **_k):
        raise keycloak.KeycloakUnavailable("down")

    kc.list_sessions = down  # type: ignore[method-assign]
    kc.logout_all = down  # type: ignore[method-assign]
    _a, t = mk(client, member)
    r = client.post("/v1/security/sign-out-everywhere", headers=auth(member))
    # Before: 503 and nothing revoked. Now: local revocations commit, the logout waits on the outbox.
    assert r.status_code == 200 and r.json()["ended"] is None
    assert rpc(client, t["token"], "tools/list").status_code == 401
    db.expire_all()
    row = db.scalar(select(SideEffect).where(SideEffect.kind == signout.LOGOUT_KIND))
    assert row is not None and row.status == "pending" and row.attempts == 1
    del kc.logout_all  # Keycloak is back: the retry logs everything out
    kc.sessions["sub-ada"] = [{"id": "s9", "start": 1, "last_access": 2, "clients": []}]
    row.next_attempt_at = utcnow() - timedelta(seconds=1)
    db.commit()
    sideeffects.drain(db)
    db.commit()
    assert kc.sessions["sub-ada"] == []


def test_engine_signout_runs_when_the_bridge_supports_it(client, db, kc, member, chat):
    ended: list[str] = []
    chat.end_user_sessions = ended.append  # type: ignore[attr-defined]
    out = client.post("/v1/security/sign-out-everywhere", headers=auth(member)).json()
    assert out["chat"] == "queued" and ended == [member.zulip_user_id]


# ---- N16 ---------------------------------------------------------------------------------------------------------
def _login(i: int, ms: int, sub: str = "sub-ada", browser: str = "Firefox/120.0") -> dict:
    return {"id": f"ev{i}", "time": ms, "type": "LOGIN", "userId": sub, "clientId": "agora-web",
            "ipAddress": f"203.0.{i}.7", "details": {"user_agent": f"Mozilla/5.0 (X11; Linux x86_64) {browser}"}}


def _alerts(db) -> list[EventLog]:
    return [e for e in db.execute(select(EventLog).where(EventLog.type == "notify")).scalars()
            if e.payload.get("kind") == "security.new_login"]


def test_polled_keycloak_logins_raise_alerts_once(db, kc, member, monkeypatch):
    monkeypatch.setenv("AGORA_KEYCLOAK_ADMIN_URL", "http://kc.invalid")  # "configured"; the fake answers
    now = utcnow()
    base = int(now.timestamp() * 1000)
    kc.events = [_login(1, base - 60_000), _login(2, base - 30_000, browser="Chrome/120.0")]
    assert eventfeed.poll(db, now=now) == {"handled": 2, "skipped": 0}
    assert len(_alerts(db)) == 1  # first sign-in is not alerted; a new device is (before: nothing ever arrived)
    assert eventfeed.poll(db, now=now) == {"handled": 0, "skipped": 1}  # same-millisecond event: deduped
    assert len(_alerts(db)) == 1
    assert eventfeed.alerts_active(db, now)


def test_alerts_report_off_until_a_feed_works(client, db, kc, member, monkeypatch):
    o = client.get("/v1/security/overview", headers=auth(member)).json()
    item = {i["key"]: i for i in o["checkup"]}["login_alerts"]
    assert o["login_alerts"] is False and item["done"] is False  # before: always "Sign-in alerts are on"
    monkeypatch.setenv("AGORA_KEYCLOAK_ADMIN_URL", "http://kc.invalid")
    eventfeed.poll(db)
    db.commit()
    assert client.get("/v1/security/overview", headers=auth(member)).json()["login_alerts"] is True


def test_poll_failure_keeps_the_cursor_and_reports_off(db, kc, monkeypatch):
    monkeypatch.setenv("AGORA_KEYCLOAK_ADMIN_URL", "http://kc.invalid")

    def down(*_a, **_k):
        raise keycloak.KeycloakUnavailable("GET 403")

    kc.list_events = down  # type: ignore[method-assign]
    assert eventfeed.poll(db) == {"handled": 0, "skipped": 0}
    row = db.scalar(select(KeycloakEventFeed).where(KeycloakEventFeed.source == "poll"))
    assert row.last_error == "GET 403" and row.last_ok_at is None and not eventfeed.alerts_active(db)


def test_poll_is_a_noop_without_keycloak(db, monkeypatch):
    monkeypatch.delenv("AGORA_KEYCLOAK_ADMIN_URL", raising=False)
    assert eventfeed.poll(db) == {"handled": 0, "skipped": 0}


def test_poll_job_is_registered():
    from agora.jobs import all_jobs

    assert any(j.name == "security.poll_keycloak_events" and not j.missing_reason for j in all_jobs())
