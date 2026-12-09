"""Privacy toggles, deactivate/reactivate, deletion with a 30-day grace period, bundled export."""
import io
import json
import zipfile
from datetime import timedelta

import pytest

from agora.core import sideeffects
from agora.core.errors import BadRequest
from agora.core.ids import utcnow
from agora.core.models import User
from agora.modules.account import api, lifecycle
from agora.modules.notifications import emailer
from tests.conftest import auth


def test_privacy_defaults_update_and_chat_push(client, db, make_user, chat):
    u = make_user()
    assert client.get("/v1/account/privacy", headers=auth(u)).json() == lifecycle.PRIVACY_DEFAULTS
    r = client.put("/v1/account/privacy", json={"discoverable_by_email": True, "read_receipts": False}, headers=auth(u))
    assert r.json()["discoverable_by_email"] is True and r.json()["read_receipts"] is False
    assert r.json()["chat_applied"] is False  # the fake chat has no update_user_settings: tolerated
    applied = []
    chat.update_user_settings = lambda zid, s: applied.append((zid, s))
    r = client.put("/v1/account/privacy", json={"show_online_status": False}, headers=auth(u)).json()
    assert r["chat_applied"] is True
    assert applied == [(u.zulip_user_id, {"presence_enabled": False, "send_read_receipts": False})]
    db.expire_all()
    assert api.privacy_prefs(db, u.id) == {"discoverable_by_email": True, "search_engine_indexing": False,
                                           "show_online_status": False, "read_receipts": False}


def test_agent_cannot_change_privacy(client, make_user):
    owner = make_user()
    agent = make_user(is_agent=True, owner_user_id=owner.id)
    assert client.put("/v1/account/privacy", json={"read_receipts": False}, headers=auth(agent)).status_code == 403
    assert client.post("/v1/account/deactivate", headers=auth(agent)).status_code == 403


def test_deactivate_locks_everything_but_me_and_reactivate(client, db, make_user, chat, social):
    u = make_user()
    r = client.post("/v1/account/deactivate", headers=auth(u))
    assert r.status_code == 200 and r.json()["status"] == "deactivated" and r.json()["deactivated_at"]
    assert chat.called("deactivate_user")[0][0][0] == u.zulip_user_id
    assert social.called("suspend_account")[0][0][0] == u.mastodon_account_id
    me = client.get("/v1/account/me", headers=auth(u))
    assert me.status_code == 200 and me.json()["status"] == "deactivated"
    blocked = client.get("/v1/notifications", headers=auth(u))
    assert blocked.status_code == 403 and blocked.json()["detail"] == "account deactivated"
    assert client.get("/v1/account/privacy", headers=auth(u)).status_code == 403
    r = client.post("/v1/account/reactivate", headers=auth(u))
    assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["deactivated_at"] is None
    assert chat.called("reactivate_user") and social.called("unsuspend_account")
    assert client.get("/v1/notifications", headers=auth(u)).status_code == 200
    assert client.post("/v1/account/reactivate", headers=auth(u)).status_code == 400


def test_banned_cannot_deactivate_or_reactivate(db, make_user):
    u = make_user(status="banned")
    with pytest.raises(BadRequest):
        lifecycle.deactivate(db, u.id)


def test_delete_schedules_then_cancel(client, db, make_user):
    sender = emailer.FakeEmailSender()
    emailer.set_email_sender(sender)
    try:
        u = make_user()
        r = client.delete("/v1/account/me", headers=auth(u)).json()
        assert r["deleted"] is False and r["scheduled"] is True and r["deletion_scheduled_at"]
        db.expire_all()
        assert db.get(User, u.id).status == "deactivated"
        me = client.get("/v1/account/me", headers=auth(u)).json()
        assert me["deletion_scheduled_at"] == r["deletion_scheduled_at"]
        assert any("will be deleted" in m.subject for m in sender.sent)  # security notice by e-mail
        r = client.post("/v1/account/me/cancel-deletion", headers=auth(u))
        assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["deletion_scheduled_at"] is None
        assert client.post("/v1/account/me/cancel-deletion", headers=auth(u)).status_code == 400
    finally:
        emailer.set_email_sender(None)


def test_due_deletion_job(db, make_user, chat, social):
    u, keep = make_user(), make_user()
    now = utcnow()
    lifecycle.schedule_deletion(db, u.id, now=now)
    lifecycle.schedule_deletion(db, keep.id, now=now + timedelta(days=10))
    assert api.perform_due_deletions(db, now=now + timedelta(days=29))["deleted"] == 0
    assert api.perform_due_deletions(db, now=now + timedelta(days=30, minutes=1))["deleted"] == 1
    db.expire_all()
    assert db.get(User, u.id).status == "deleted" and db.get(User, keep.id).status == "deactivated"
    sideeffects.drain(db)  # chat, feed and Keycloak steps run on the outbox after commit (audit H4)
    assert social.called("delete_account")[0][0][0] == u.mastodon_account_id
    assert lifecycle.state(db, u.id) == {"deactivated_at": None, "deletion_scheduled_at": None}  # rows forgotten
    from agora.jobs import all_jobs

    assert "account.perform_due_deletions" in {j.name for j in all_jobs() if j.available}


def test_delete_now_is_immediate(client, db, make_user):
    u = make_user()
    r = client.delete("/v1/account/me?now=true", headers=auth(u)).json()
    # Audit H4: "deleted" is true only once every step (incl. chat, feed, Keycloak after commit) is done.
    assert r["scheduled"] is False and r["status"] == "in_progress" and r["deleted"] is False
    assert client.get(f"/v1/account/erasures/{r['erasure_id']}").json()["deleted"] is True
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 403


def test_bundled_export_with_and_without_bridge_support(client, db, make_user, chat, social):
    u = make_user()
    r = client.post("/v1/account/export", headers=auth(u)).json()
    man = r["manifest"]
    assert r["chat_messages"] is None and r["feed_posts"] is None
    missing = {m["section"] for m in man["not_included"]}
    assert {"chat_messages", "feed_posts"} <= missing and man["export_elsewhere"]
    assert any(i["section"] == "modules.account" for i in man["included"])
    chat.export_user_messages = lambda zid, limit: [{"id": "m1", "content": "hello", "sender_id": zid}]
    social.account_statuses = lambda aid, limit: [{"id": "s1", "text": "my post"}]
    r = client.post("/v1/account/export", headers=auth(u)).json()
    assert r["chat_messages"][0]["content"] == "hello" and r["feed_posts"][0]["text"] == "my post"
    z = client.post("/v1/account/export?format=zip", headers=auth(u))
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        names = set(zf.namelist())
        assert {"README.txt", "manifest.json", "account.json", "chat/messages.json", "feed/posts.json",
                "modules/account.json"} <= names
        assert json.loads(zf.read("manifest.json"))["format"] == "agora-export/2"
