"""Chats screen API: previews, unread state, exact deep links, provisioning status (Kimi V1 Phase 2 item 4)."""
from __future__ import annotations

from sqlalchemy import select

from agora.core import events, sideeffects
from agora.core.groups import CHAT_ADD, add_member, create_group
from agora.core.models import User
from agora.core.sideeffects import SideEffect
from agora.modules.chat.models import ReadMarker
from tests.conftest import auth


def _world(db, make_user, chat):
    ann, bo, cy = make_user("Ann"), make_user("Bo"), make_user("Cy")
    g = create_group(db, "Soil lab (2026)", ann.id, [bo.id])
    db.commit()
    cid = g.zulip_channel_id
    chat.send_as_user(bo.zulip_user_id, cid, "Hello **Ann**, see [the draft](https://x.org/d)", topic="drafts")
    dm = chat.open_dm([ann.zulip_user_id, bo.zulip_user_id], "Welcome to your intro conversation")
    return ann, bo, cy, g, cid, dm


def _conv(body, cid):
    return next(c for c in body["conversations"] if c["conversation_id"] == cid)


def test_lists_groups_and_dms_with_preview_unread_and_exact_links(client, db, make_user, chat):
    ann, bo, _cy, g, cid, dm = _world(db, make_user, chat)
    r = client.get("/v1/chat/conversations", headers=auth(ann))
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    body = r.json()
    assert body["engine"] == "ok" and body["account"]["status"] == "ready" and body["unread_source"] == "agora"
    grp = _conv(body, cid)
    assert grp["kind"] == "group" and grp["group_id"] == g.id and grp["title"] == "Soil lab (2026)"
    assert grp["membership"] == "member" and grp["unread"] == 1
    assert grp["last_message"]["preview"] == "Hello Ann, see the draft"
    assert grp["last_message"]["sender_name"] == "Bo" and grp["last_message"]["sender_is_me"] is False
    assert grp["narrow"].startswith(f"#narrow/channel/{cid}-Soil-lab-.28")
    assert grp["latest_narrow"].endswith(f"/topic/drafts/near/{grp['last_message']['id']}")
    d = _conv(body, dm)
    assert d["kind"] == "dm" and d["title"] == "Bo" and d["user_ids"] == [bo.id] and d["unread"] == 1
    assert d["narrow"] == f"#narrow/dm/{bo.zulip_user_id}-dm"  # the viewer's own id is not in the link
    assert body["total_unread"] == 2


def test_unread_state_survives_reload_and_new_messages(client, db, make_user, chat):
    ann, bo, _cy, _g, cid, dm = _world(db, make_user, chat)
    last = _conv(client.get("/v1/chat/conversations", headers=auth(ann)).json(), cid)["last_message"]["id"]
    r = client.post("/v1/chat/conversations/read", json={"conversation_id": cid, "message_id": last}, headers=auth(ann))
    assert r.status_code == 200
    again = client.get("/v1/chat/conversations", headers=auth(ann)).json()  # "reload": a new request
    assert _conv(again, cid)["unread"] == 0 and _conv(again, dm)["unread"] == 1
    assert client.get("/v1/chat/unread", headers=auth(ann)).json()["total"] == 1
    chat.send_as_user(bo.zulip_user_id, cid, "one more", topic="drafts")
    assert _conv(client.get("/v1/chat/conversations", headers=auth(ann)).json(), cid)["unread"] == 1
    # Bo's own messages are never unread for Bo.
    assert _conv(client.get("/v1/chat/conversations", headers=auth(bo)).json(), cid)["unread"] == 0
    assert client.post("/v1/chat/read-all", headers=auth(ann)).json()["marked"] == 2
    assert client.get("/v1/chat/unread", headers=auth(ann)).json()["total"] == 0


def test_only_the_members_own_conversations(client, db, make_user, chat):
    ann, _bo, cy, _g, cid, dm = _world(db, make_user, chat)
    body = client.get("/v1/chat/conversations", headers=auth(cy)).json()
    assert body["conversations"] == []
    assert ("recent_conversations", (cy.zulip_user_id, []), {}) in chat.calls  # Ann's channel was never even read
    for conv in (cid, dm):
        assert client.get("/v1/chat/conversation", params={"id": conv}, headers=auth(cy)).status_code == 404
        r = client.post("/v1/chat/conversations/read", json={"conversation_id": conv, "message_id": "m1"}, headers=auth(cy))
        assert r.status_code == 403
    one = client.get("/v1/chat/conversation", params={"id": dm}, headers=auth(ann)).json()
    assert one["conversation"]["conversation_id"] == dm and len(one["conversations"]) == 1


def test_no_message_text_is_stored(client, db, make_user, chat):
    ann, _bo, _cy, _g, _cid, _dm = _world(db, make_user, chat)
    client.post("/v1/chat/read-all", headers=auth(ann))
    rows = db.scalars(select(ReadMarker)).all()
    assert rows and all("Hello" not in (r.message_id + r.conversation_id) for r in rows)
    assert {c.name for c in ReadMarker.__table__.columns} == {"id", "user_id", "conversation_id", "message_id", "updated_at"}


def test_markers_never_move_backwards_and_own_reply_clears_unread(db, make_user):
    from agora.modules.chat import service

    u = make_user()
    service.set_marker(db, u.id, "42", "100")
    service.set_marker(db, u.id, "42", "90")  # a stale tab
    assert service.markers_for(db, u.id)["42"] == "100"
    msgs = [{"id": str(i), "sender_id": "other", "read": None} for i in (95, 101, 102)]
    assert service._unread(msgs, "100", "me") == (2, False)
    msgs.append({"id": "103", "sender_id": "me", "read": None})
    assert service._unread(msgs, "100", "me") == (0, False)
    # Replying in the chat app: the inbound chat.message event moves the marker.
    events.publish(db, "chat.message", {"message_id": "150", "user_id": u.id, "channel_id": "42", "conversation_id": None})
    assert service.markers_for(db, u.id)["42"] == "150"


def test_unread_counts_stop_at_the_window(db, make_user):
    from agora.modules.chat import service

    msgs = [{"id": f"m{i}", "sender_id": "other", "read": None} for i in range(service.PER_CONVERSATION)]
    assert service._unread(msgs, None, "me") == (service.PER_CONVERSATION, True)
    assert service._unread(msgs, "m-unknown", "me")[1] is True


def test_member_scoped_reads_use_the_engines_read_flags(client, db, make_user, chat):
    ann, _bo, _cy, _g, cid, _dm = _world(db, make_user, chat)
    chat.member_scoped.add(ann.zulip_user_id)
    chat.read_by[ann.zulip_user_id] = {chat.messages[cid][-1]["id"]}  # read in the chat app
    body = client.get("/v1/chat/conversations", headers=auth(ann)).json()
    assert body["unread_source"] == "engine+agora" and _conv(body, cid)["unread"] == 0


def test_blocked_people(client, db, make_user, chat):
    ann, bo, _cy, _g, cid, dm = _world(db, make_user, chat)
    from agora.modules.moderation import service as moderation

    moderation.block(db, bo.id, ann.id)  # Bo blocked Ann: hidden from Ann too (either direction)
    db.commit()
    body = client.get("/v1/chat/conversations", headers=auth(ann)).json()
    assert all(c["conversation_id"] != dm for c in body["conversations"])
    last = _conv(body, cid)["last_message"]
    assert last["preview"] is None and last["hidden"] == "blocked" and last["sender_name"] == ""


def test_engine_unreachable_still_lists_groups(client, db, make_user, chat):
    ann, _bo, _cy, _g, cid, _dm = _world(db, make_user, chat)
    chat.conversations_unreachable = True
    r = client.get("/v1/chat/conversations", headers=auth(ann))
    assert r.status_code == 200
    body = r.json()
    assert body["engine"] == "unreachable"
    grp = _conv(body, cid)
    assert grp["available"] is False and grp["last_message"] is None and grp["narrow"].startswith("#narrow/channel/")


def test_absolute_links_when_public_url_is_set(client, db, make_user, chat, monkeypatch):
    monkeypatch.setenv("AGORA_CHAT_PUBLIC_URL", "https://chat.example.org/")
    ann, _bo, _cy, _g, cid, _dm = _world(db, make_user, chat)
    grp = _conv(client.get("/v1/chat/conversations", headers=auth(ann)).json(), cid)
    assert grp["url"] == "https://chat.example.org/" + grp["narrow"]


def test_agents_and_unchecked_members_are_refused(client, db, make_user):
    owner = make_user()
    agent = make_user(is_agent=True, owner_user_id=owner.id)
    assert client.get("/v1/chat/conversations", headers=auth(agent)).status_code == 403
    unchecked = make_user(adult_confirmed=False)
    assert client.get("/v1/chat/conversations", headers=auth(unchecked)).status_code == 403
    teen = make_user(adult_confirmed=False, age_checked=True)
    assert client.get("/v1/chat/conversations", headers=auth(teen)).status_code == 200


def test_provisioning_pending_failed_and_retry(client, db, make_user, chat):
    from agora.modules.account.models import AccountProvisioning

    u = make_user(zulip_user_id=None)
    s = client.get("/v1/chat/status", headers=auth(u)).json()
    assert s["account"]["status"] == "pending" and s["account"]["can_retry"] is True
    assert client.get("/v1/chat/conversations", headers=auth(u)).json()["engine"] == "no_account"
    db.add(AccountProvisioning(user_id=u.id, zulip_status="failed", zulip_error="engine said no", attempts=3))
    db.commit()
    s = client.get("/v1/chat/status", headers=auth(u)).json()
    assert s["account"]["status"] == "failed" and "engine said no" not in str(s)
    r = client.post("/v1/chat/status/retry", headers=auth(u)).json()
    assert r["account"]["queued"] is True  # queued on the outbox and run after commit
    db.expire_all()
    assert db.get(User, u.id).zulip_user_id and chat.called("create_user")
    assert client.get("/v1/chat/status", headers=auth(u)).json()["account"]["status"] == "ready"
    again = client.post("/v1/chat/status/retry", headers=auth(u)).json()
    assert again["account"]["queued"] is False


def test_retry_cooldown(client, db, make_user):
    from agora.core.ids import utcnow
    from agora.modules.account.models import AccountProvisioning

    u = make_user(zulip_user_id=None)
    db.add(AccountProvisioning(user_id=u.id, zulip_status="failed", attempts=1, last_attempt_at=utcnow()))
    db.commit()
    r = client.post("/v1/chat/status/retry", headers=auth(u)).json()
    assert r["account"]["queued"] is False and 0 < r["account"]["retry_after"] <= 30


def test_channel_membership_failed_then_retried_only_for_current_groups(client, db, make_user, chat):
    ann, bo = make_user("Ann"), make_user("Bo")
    g1 = create_group(db, "One", ann.id)
    g2 = create_group(db, "Two", ann.id)
    db.commit()
    add_member(db, g1.id, bo.id)
    add_member(db, g2.id, bo.id)
    db.flush()
    for r in db.scalars(select(SideEffect).where(SideEffect.kind == CHAT_ADD)).all():
        r.status = "dead"  # the engine refused every attempt
    from agora.core.groups import remove_member

    remove_member(db, g2.id, bo.id)
    db.commit()
    s = client.get("/v1/chat/status", headers=auth(bo)).json()
    assert s["groups"] == [{"group_id": g1.id, "title": "One", "membership": "failed"}]
    conv = _conv(client.get("/v1/chat/conversations", headers=auth(bo)).json(), g1.zulip_channel_id)
    assert conv["membership"] == "failed" and conv["last_message"] is None  # no preview before they are in
    r = client.post("/v1/chat/status/retry", headers=auth(bo)).json()
    assert r["channels_requeued"] == 1  # g2 (left) is not replayed
    db.expire_all()
    states = {r.payload["channel_id"]: r.status for r in db.scalars(select(SideEffect).where(SideEffect.kind == CHAT_ADD))}
    # g2's dead add was superseded by the leave (review finding 2: newest intent per group+member wins)
    assert states[g1.zulip_channel_id] == "pending" and states[g2.zulip_channel_id] == "done"
    assert client.get("/v1/chat/status", headers=auth(bo)).json()["groups"][0]["membership"] == "pending"
    sideeffects.drain(db)
    db.commit()
    assert client.get("/v1/chat/status", headers=auth(bo)).json()["groups"][0]["membership"] == "member"


def test_user_deleted_drops_markers_and_export(db, make_user):
    from agora.modules.chat import api, service

    u = make_user()
    service.set_marker(db, u.id, "42", "7")
    assert api.export_user_data(db, u.id)["read_markers"][0]["message_id"] == "7"
    from agora.modules.chat.handlers import on_user_deleted

    on_user_deleted(db, {"user_id": u.id})
    assert api.export_user_data(db, u.id)["read_markers"] == []


def test_conversation_link_api(db, make_user, chat):
    from agora.modules.chat import api

    ann, bo, cy, _g, cid, dm = _world(db, make_user, chat)
    assert api.conversation_link(db, ann.id, cid)["narrow"] == f"#narrow/channel/{cid}"
    assert api.conversation_link(db, ann.id, dm)["narrow"] == f"#narrow/dm/{bo.zulip_user_id}-dm"
    assert api.conversation_link(db, cy.id, dm) is None


def test_chat_notifications_carry_the_canonical_conversation(db, make_user):
    """Kimi chat contract: Agora notifications deep-link back to the same conversation the Chats list shows."""
    from agora.modules.notifications.models import NotificationItem as Notification

    ann, bo = make_user("Ann"), make_user("Bo")
    conv = f"dm:1,{ann.zulip_user_id},{bo.zulip_user_id}"
    events.publish(db, "chat.message", {"message_id": "77", "user_id": bo.id, "conversation_id": conv, "channel_id": None,
                                        "group_id": None, "topic": None, "text": "hi", "recipient_user_ids": [ann.id]})
    n = db.scalars(select(Notification).where(Notification.user_id == ann.id)).one()
    assert n.data["conversation_id"] == conv and "channel_id" not in n.data
