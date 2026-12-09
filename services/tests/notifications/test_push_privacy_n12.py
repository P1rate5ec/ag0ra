"""Third-pass audit N12 (PoCs B8, E4): lock screens and Apple/Google push servers must not see group or person names
by default; chat notifications store a reference, not text; old items are pruned. Fake push providers (no network)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agora.core import events
from agora.core import groups as core_groups
from agora.core.notify import notify
from agora.modules.notifications import api, providers, pushprivacy, service
from agora.modules.notifications.models import NotificationItem
from tests.conftest import auth

SENSITIVE = "Whistleblower support: Pharma X"


@pytest.fixture
def fake():
    f = providers.FakeProvider()
    providers.set_providers({"ios": f, "android": f, "web": f})
    yield f
    providers.set_providers(None)


def test_group_names_never_reach_the_push_server_by_default(client, db, make_user, fake):
    admin, asker = make_user("Admin"), make_user("Asker")
    g = core_groups.create_group(db, SENSITIVE, admin.id)
    db.commit()
    service.register_device(db, admin.id, "ios", "tok-admin")
    db.commit()
    r = client.post(f"/v1/groups/{g.id}/join-requests", json={"note": ""}, headers=auth(asker))
    assert r.status_code == 201, r.text  # the real join-request path sends "Join request for <group name>"
    service.process_outbox(db)
    assert fake.sent, "a push was sent"
    for _token, msg in fake.sent:
        assert "Whistleblower" not in msg.title + msg.body and "Pharma" not in str(msg.data)
        assert msg.title.endswith("on Agora")
    # the in-app item (shown after unlock) keeps the real title
    assert any(SENSITIVE in i.title for i in db.query(NotificationItem).filter_by(user_id=admin.id))


def test_previews_setting_shows_real_title_and_body(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "android", "t")
    service.update_prefs(db, u.id, push_include_body=True)
    notify(db, u.id, "group_join_request", f"Join request for {SENSITIVE}", "hi")
    service.process_outbox(db)
    assert fake.sent[-1][1].title == f"Join request for {SENSITIVE}" and fake.sent[-1][1].body == "hi"


def test_chat_notifications_store_no_message_text(db, make_user, fake):
    a, b = make_user("Ann"), make_user("Bob")
    events.publish(db, "chat.message", {"message_id": "m1", "user_id": a.id, "recipient_user_ids": [b.id],
                                        "text": "my unpublished result is X=42"})
    item = db.query(NotificationItem).filter_by(user_id=b.id).one()
    assert item.body == "" and "X=42" not in str(item.data)


def test_retention_job_prunes_old_items_and_legacy_chat_text(db, make_user):
    u = make_user()
    now = datetime.now(UTC)
    db.add(NotificationItem(user_id=u.id, kind="x", title="old", body="", data={}, source="agora",
                            created_at=now - timedelta(days=pushprivacy.RETENTION_DAYS + 1)))
    db.add(NotificationItem(user_id=u.id, kind="chat.message", title="New message", body="legacy secret text",
                            data={}, source="chat", created_at=now))
    db.commit()
    out = api.prune_items(db)
    assert out == {"deleted": 1, "chat_text_cleared": 1}
    assert [i.body for i in db.query(NotificationItem).filter_by(user_id=u.id)] == [""]
    assert api.prune_items(db) == {"deleted": 0, "chat_text_cleared": 0}  # idempotent


def test_chat_engine_relay_makes_the_ios_alert_generic(client, db, make_user, fake, monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_RELAY_SECRET", "s3cret")
    u, v = make_user(), make_user()
    service.register_device(db, u.id, "ios", "a-quiet")
    service.register_device(db, v.id, "ios", "a-preview")
    service.update_prefs(db, v.id, push_include_body=True)
    db.commit()
    alert = {"title": f"#{SENSITIVE} > leak", "subtitle": "Dana:", "body": "New message"}
    body = {"apple_devices": ["a-quiet", "a-preview"], "apns_payload": {"aps": {"alert": alert, "badge": 1}, "zulip": {"x": 1}}}
    r = client.post("/v1/notifications/relay/zulip", json=body, headers={"X-Agora-Relay-Secret": "s3cret"})
    assert r.status_code == 200
    sent = {tok: msg.raw for tok, msg in fake.sent}
    assert "Whistleblower" not in str(sent["a-quiet"]["aps"]) and sent["a-quiet"]["aps"]["badge"] == 1
    assert sent["a-quiet"]["zulip"] == {"x": 1}  # routing data for the app is kept
    assert sent["a-preview"]["aps"]["alert"] == alert
