from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agora.core import events
from agora.core.notify import notify
from agora.modules.notifications import api, providers, service
from agora.modules.notifications.models import NotificationItem, PushDevice, PushOutbox
from tests.conftest import auth


@pytest.fixture
def fake():
    f = providers.FakeProvider()
    providers.set_providers({"ios": f, "android": f, "web": providers.WebPushProvider()})
    yield f
    providers.set_providers(None)


def test_notify_stores_and_lists(client, db, make_user):
    u, other = make_user(), make_user()
    notify(db, u.id, "request.received", "New request", "from Ada", {"request_id": "r1"})
    db.commit()
    r = client.get("/v1/notifications", headers=auth(u)).json()
    assert r["unread_count"] == 1 and r["items"][0]["title"] == "New request"
    assert client.get("/v1/notifications", headers=auth(other)).json()["items"] == []
    iid = r["items"][0]["id"]
    assert client.post(f"/v1/notifications/{iid}/read", headers=auth(other)).status_code == 404  # no IDOR
    assert client.post(f"/v1/notifications/{iid}/read", headers=auth(u)).json()["read"] is True
    assert client.get("/v1/notifications/unread-count", headers=auth(u)).json() == {"unread_count": 0}


def test_mark_all_read(client, db, make_user):
    u = make_user()
    for i in range(3):
        notify(db, u.id, "x", f"t{i}")
    db.commit()
    assert api.unread_count(db, u.id) == 3
    assert client.post("/v1/notifications/read-all", headers=auth(u)).json()["marked"] == 3
    assert client.get("/v1/notifications?unread_only=true", headers=auth(u)).json()["items"] == []


def test_preferences_in_app_off_and_prefix(client, db, make_user):
    u = make_user()
    r = client.put("/v1/notifications/preferences", headers=auth(u),
                   json={"kinds": {"feed": {"in_app": False, "push": False}}})
    assert r.status_code == 200
    notify(db, u.id, "feed.follow", "f")
    notify(db, u.id, "chat.message", "c")
    db.commit()
    kinds = [i["kind"] for i in client.get("/v1/notifications", headers=auth(u)).json()["items"]]
    assert kinds == ["chat.message"]
    assert db.execute(select(PushOutbox)).scalars().all()[0].message["kind"] == "chat.message"
    bad = client.put("/v1/notifications/preferences", headers=auth(u), json={"timezone": "Mars/Base"})
    assert bad.status_code == 400
    assert client.put("/v1/notifications/preferences", headers=auth(u), json={"quiet_start": "25:00"}).status_code == 400


def test_device_registry_dedupes(client, db, make_user):
    a, b = make_user(), make_user()
    h = {"platform": "ios", "token": "tok1", "app_version": "1.0"}
    assert client.post("/v1/notifications/devices", headers=auth(a), json=h).status_code == 201
    client.post("/v1/notifications/devices", headers=auth(a), json=h)
    client.post("/v1/notifications/devices", headers=auth(b), json=h)  # same phone, new user: moves
    assert [d.user_id for d in db.execute(select(PushDevice)).scalars()] == [b.id]
    assert client.post("/v1/notifications/devices", headers=auth(a), json={**h, "platform": "tv"}).status_code == 400
    assert client.delete("/v1/notifications/devices?token=tok1", headers=auth(a)).json() == {"removed": False}
    assert client.delete("/v1/notifications/devices?token=tok1", headers=auth(b)).json() == {"removed": True}


def test_push_minimal_payload_and_body_opt_in(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "ios", "t1")
    notify(db, u.id, "chat.message", "New message", "secret text")
    service.process_outbox(db)
    (token, msg), = fake.sent
    assert token == "t1" and msg.title == "New message on Agora" and msg.body == ""  # audit N12: generic by default
    assert set(msg.data) == {"kind", "item_id"}
    service.update_prefs(db, u.id, push_include_body=True)
    notify(db, u.id, "chat.message", "New message", "secret text")
    service.process_outbox(db)
    assert fake.sent[-1][1].body == "secret text" and fake.sent[-1][1].title == "New message"


def test_outbox_retry_backoff_and_prune(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "ios", "good")
    service.register_device(db, u.id, "android", "flaky")
    service.register_device(db, u.id, "ios", "dead")
    fake.responses = {"flaky": providers.TRANSIENT, "dead": providers.UNREGISTERED}
    notify(db, u.id, "x", "hello")
    now = datetime.now(UTC) + timedelta(seconds=1)
    st = service.process_outbox(db, now=now)
    assert st["retry"] == 1 and st["pruned"] == 1
    assert [t for t, _ in fake.sent] == ["good"]
    assert {d.token for d in service.devices_of(db, u.id)} == {"good", "flaky"}
    assert service.process_outbox(db, now=now)["retry"] == 0  # not due yet
    fake.responses = {}
    st = service.process_outbox(db, now=now + timedelta(seconds=31))
    assert st["sent"] == 1
    assert [t for t, _ in fake.sent] == ["good", "flaky"]  # good not re-sent
    assert db.execute(select(PushOutbox)).scalar_one().status == "sent"


def test_outbox_gives_up(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "ios", "t")
    fake.responses = {"t": providers.TRANSIENT}
    notify(db, u.id, "x", "y")
    now = datetime.now(UTC) + timedelta(seconds=1)
    for i in range(service.MAX_ATTEMPTS):
        service.process_outbox(db, now=now + timedelta(days=i))
    assert db.execute(select(PushOutbox)).scalar_one().status == "failed"


def test_no_devices_and_survives_restart(db, make_user, fake):
    u = make_user()
    notify(db, u.id, "x", "y")
    db.commit()
    assert db.execute(select(PushOutbox)).scalar_one().status == "pending"  # persisted, not sent inline
    assert api.process_outbox(db)["no_devices"] == 1


def test_quiet_hours_defer_push(db, make_user):
    u = make_user()
    service.update_prefs(db, u.id, quiet_start="22:00", quiet_end="07:00", timezone_name="America/New_York")
    now = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)  # 22:00 previous day in New York (EST)
    notify(db, u.id, "x", "y")
    db.flush()
    prefs = service.get_prefs(db, u.id)
    assert service.quiet_until(now, prefs) == datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    assert service.quiet_until(datetime(2026, 12, 6, 15, 0, tzinfo=UTC), prefs) is None
    item = service.deliver(db, u.id, "x", "late", now=now)
    assert item is not None  # still shown in-app
    row = db.execute(select(PushOutbox).order_by(PushOutbox.created_at.desc())).scalars().all()
    assert any(r.next_attempt_at.replace(tzinfo=UTC) == datetime(2026, 12, 6, 12, 0, tzinfo=UTC) for r in row)


def test_chat_message_ingestion(db, make_user, monkeypatch):
    sender, rcpt = make_user("Ada"), make_user()
    p = {"message_id": "m1", "user_id": sender.id, "recipient_user_ids": [rcpt.id, sender.id], "text": "hi there"}
    events.publish(db, "chat.message", p)
    events.publish(db, "chat.message", p)  # duplicate delivery
    items = db.execute(select(NotificationItem)).scalars().all()
    assert len(items) == 1 and items[0].user_id == rcpt.id and items[0].title == "New message from Ada"
    assert items[0].source == "chat"
    # blocked sender is not notified
    from agora.modules.notifications import handlers
    monkeypatch.setattr(handlers, "_blocked", lambda db, a, b: True)
    events.publish(db, "chat.message", {**p, "message_id": "m2"})
    assert len(db.execute(select(NotificationItem)).scalars().all()) == 1


def test_feed_notification_and_user_deleted(db, make_user):
    u = make_user()
    events.publish(db, "feed.notification", {"user_id": u.id, "type": "follow", "id": "f1"})
    events.publish(db, "feed.notification", {"user_id": u.id, "type": "follow", "id": "f1"})
    items = db.execute(select(NotificationItem)).scalars().all()
    assert len(items) == 1 and items[0].kind == "feed.follow" and items[0].title == "New follower"
    service.register_device(db, u.id, "ios", "tt")
    exported = api.export_user_data(db, u.id)
    assert exported["devices"][0]["token_suffix"] == "tt" and len(exported["notifications"]) == 1
    events.publish(db, "user.deleted", {"user_id": u.id})
    assert api.export_user_data(db, u.id) == {"notifications": [], "preferences": None, "devices": []}


def test_zulip_relay(client, fake, monkeypatch):
    body = {"apple_devices": ["a1", "a2"], "android_devices": ["g1"], "apns_payload": {"aps": {"alert": "x"}},
            "gcm_payload": {"k": "v"}}
    assert client.post("/v1/notifications/relay/zulip", json=body).status_code == 503  # not configured
    monkeypatch.setenv("AGORA_ZULIP_RELAY_SECRET", "s3cret")
    assert client.post("/v1/notifications/relay/zulip", json=body).status_code == 401
    assert client.post("/v1/notifications/relay/zulip", json=body, headers={"Authorization": "Basic Zm9vOndyb25n"}).status_code == 401
    fake.responses = {"a2": providers.UNREGISTERED}
    r = client.post("/v1/notifications/relay/zulip", json=body, headers={"X-Agora-Relay-Secret": "s3cret"})
    assert r.status_code == 200
    j = r.json()
    assert j["total_apple_devices"] == 1 and j["total_android_devices"] == 1
    assert j["deleted_devices"]["apple_devices"] == ["a2"]
    import base64
    basic = "Basic " + base64.b64encode(b"uuid:s3cret").decode()
    assert client.post("/v1/notifications/relay/zulip", json=body, headers={"Authorization": basic}).status_code == 200
