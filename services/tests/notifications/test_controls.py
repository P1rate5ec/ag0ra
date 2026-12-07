"""Pause all, security bypass, controls card, test notification, e-mail (security now, daily digest), unsubscribe."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agora.core.notify import notify
from agora.modules.notifications import api, emailer, mail, providers, service
from agora.modules.notifications.models import EmailOutbox, NotificationItem, PushOutbox
from tests.conftest import auth

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture
def fake():
    f = providers.FakeProvider()
    providers.set_providers({"ios": f, "android": f, "web": f})
    yield f
    providers.set_providers(None)


@pytest.fixture
def outbox():
    f = emailer.FakeEmailSender()
    emailer.set_email_sender(f)
    yield f
    emailer.set_email_sender(None)


def test_pause_skips_push_but_not_security_or_in_app(db, make_user, fake, outbox):
    u = make_user()
    service.set_pause(db, u.id, "8h", now=NOW)
    service.deliver(db, u.id, "chat.message", "hi", "secret text", now=NOW)
    service.deliver(db, u.id, "security.new_sign_in", "New sign-in", "Firefox on Linux", now=NOW)
    assert db.execute(select(NotificationItem)).scalars().all().__len__() == 2  # in-app still collects
    rows = db.execute(select(PushOutbox)).scalars().all()
    assert [r.message["kind"] for r in rows] == ["security.new_sign_in"]
    # security mail went out at once, with the account text but a footer and unsubscribe link
    assert len(outbox.sent) == 1 and outbox.sent[0].to == u.email
    assert "Firefox on Linux" in outbox.sent[0].text and "/v1/notifications/unsubscribe?token=" in outbox.sent[0].text
    assert outbox.sent[0].headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    # after the pause ends pushes flow again
    service.deliver(db, u.id, "chat.message", "later", now=NOW + timedelta(hours=9))
    assert len(db.execute(select(PushOutbox)).scalars().all()) == 2


def test_security_ignores_quiet_hours(db, make_user, fake, outbox):
    u = make_user()
    service.update_prefs(db, u.id, quiet_start="00:00", quiet_end="23:59", timezone_name="UTC")
    service.deliver(db, u.id, "security.password_changed", "Password changed", now=NOW)
    service.deliver(db, u.id, "x", "normal", now=NOW)
    rows = {r.message["kind"]: r for r in db.execute(select(PushOutbox)).scalars()}
    assert service.mail.aware(rows["security.password_changed"].next_attempt_at) == NOW
    assert service.mail.aware(rows["x"].next_attempt_at) > NOW


def test_pause_routes_and_forever(client, db, make_user):
    u = make_user()
    r = client.post("/v1/notifications/pause", json={"duration": "1h"}, headers=auth(u)).json()
    assert r["paused_until"] and r["paused_indefinitely"] is False
    r = client.post("/v1/notifications/pause", json={"duration": "forever"}, headers=auth(u)).json()
    assert r["paused_until"] is None and r["paused_indefinitely"] is True
    assert client.post("/v1/notifications/pause", json={"duration": "2y"}, headers=auth(u)).status_code == 400
    r = client.delete("/v1/notifications/pause", headers=auth(u)).json()
    assert r["paused_until"] is None and r["paused_indefinitely"] is False


def test_controls_card_and_test_notification(client, db, make_user, fake):
    u = make_user()
    client.put("/v1/notifications/preferences", headers=auth(u), json={"kinds": {"feed": {"email_digest": True}}})
    c = client.get("/v1/notifications/controls", headers=auth(u)).json()
    assert c["email"] == {"address": u.email, "digest_kinds": ["feed"], "digest_on": True, "opted_out": False}
    assert c["webpush"]["subscriptions"] == 0
    client.post("/v1/notifications/pause", json={"duration": "forever"}, headers=auth(u))
    client.post("/v1/notifications/devices", headers=auth(u), json={"platform": "ios", "token": "t1"})
    r = client.post("/v1/notifications/test", headers=auth(u)).json()
    assert r == {"devices": 1, "sent": 1} and fake.sent[0][1].title == "Test notification from Agora"


def test_digest_daily_titles_only_and_unsubscribe(client, db, make_user, outbox):
    u, quiet = make_user(), make_user()
    service.update_prefs(db, u.id, kinds={"chat": {"email_digest": True}})
    service.update_prefs(db, quiet.id, kinds={"chat": {"email_digest": False}})
    for who in (u, quiet):
        service.deliver(db, who.id, "chat.message", "New message from Ada", "my private words", now=NOW - timedelta(hours=2))
    service.deliver(db, u.id, "feed.follow", "New follower", now=NOW - timedelta(hours=1))  # digest off for feed
    assert mail.send_digests(db, now=NOW)["queued"] == 1
    assert mail.send_digests(db, now=NOW + timedelta(hours=1))["queued"] == 0  # once a day
    assert api.process_outbox(db)["sent"] == 0  # pushes; the digest row is due at NOW
    mail.process_email_outbox(db, now=NOW)
    assert len(outbox.sent) == 1
    msg = outbox.sent[0]
    assert msg.to == u.email and "New message from Ada" in msg.text and "New follower" not in msg.text
    assert "my private words" not in msg.text  # bodies only with email_include_body
    token = mail.unsubscribe_token(u.id)
    assert mail.user_from_token(token) == u.id and mail.user_from_token(token[:-2] + "xx") is None
    db.commit()
    assert client.get("/v1/notifications/unsubscribe?token=bad.token").status_code == 400
    r = client.get(f"/v1/notifications/unsubscribe?token={token}")
    assert r.status_code == 200 and "unsubscribed" in r.text
    assert client.post(f"/v1/notifications/unsubscribe?token={token}").status_code == 200
    db.expire_all()
    assert service.get_prefs(db, u.id).email_opt_out is True
    service.deliver(db, u.id, "chat.message", "Another", now=NOW + timedelta(days=1, hours=1))
    assert mail.send_digests(db, now=NOW + timedelta(days=2))["queued"] == 0


def test_digest_with_body_opt_in_and_pause(db, make_user, outbox):
    u = make_user()
    service.update_prefs(db, u.id, kinds={"*": {"email_digest": True}}, email_include_body=True)
    service.deliver(db, u.id, "x", "Title", "Body text", now=NOW - timedelta(hours=1))
    service.set_pause(db, u.id, "24h", now=NOW - timedelta(minutes=5))
    assert mail.send_digests(db, now=NOW)["queued"] == 0
    service.set_pause(db, u.id, None)
    assert mail.send_digests(db, now=NOW)["queued"] == 1
    mail.process_email_outbox(db, now=NOW)
    assert "Body text" in outbox.sent[0].text


def test_email_retry_then_fail(db, make_user, outbox):
    u = make_user()
    outbox.fail_with = OSError("smtp down")
    service.deliver(db, u.id, "security.x", "Alert", now=NOW)
    row = db.execute(select(EmailOutbox)).scalar_one()
    assert row.status == "pending" and row.attempts == 1
    outbox.fail_with = None
    assert mail.process_email_outbox(db, now=NOW + timedelta(minutes=5))["sent"] == 1


def test_smtp_sender_uses_starttls_and_login():
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self):
            calls.append(("ehlo",))

        def starttls(self, context):
            calls.append(("starttls",))

        def login(self, user, pw):
            calls.append(("login", user))

        def send_message(self, msg):
            calls.append(("send", msg["To"], msg["Subject"], msg["List-Unsubscribe"]))

    s = emailer.SmtpEmailSender("smtp.example", 587, "agora", "pw", "Agora <no-reply@agora.example>", smtp_factory=FakeSMTP)
    s.send(emailer.Email("a@b.org", "Hi", "text", {"List-Unsubscribe": "<https://x/u>"}))
    assert ("starttls",) in calls and ("login", "agora") in calls
    assert calls[-1] == ("send", "a@b.org", "Hi", "<https://x/u>")
    assert calls.index(("starttls",)) < calls.index(("login", "agora"))


def test_notify_security_through_core(db, make_user, fake, outbox):
    u = make_user()
    notify(db, u.id, "security.recovery_codes_used", "A recovery code was used")
    assert len(outbox.sent) == 1
