"""Chat and feed engines -> Agora, and moderation -> engines, against the real live-local stack.

Chat part: a running Agora API (uvicorn) that the chat engine can reach, configured as the engine's outgoing-webhook
target, sharing a Postgres database with this test. Skipped unless these are set (see docs/DEFECTS.md LIVE-040):
  AGORA_LIVE_ZULIP_URL, AGORA_LIVE_ZULIP_BOT_EMAIL, AGORA_LIVE_ZULIP_BOT_KEY, AGORA_LIVE_ZULIP_ADMIN_EMAIL,
  AGORA_LIVE_ZULIP_ADMIN_KEY (scripts/live_local.sh), AGORA_LIVE_ZULIP_HOOK_EMAIL (the outgoing-webhook bot),
  AGORA_LIVE_AGORA_API_URL (the API, run with AGORA_DEV_AUTH=1) and AGORA_LIVE_AGORA_DB_URL (its database).
Feed part: AGORA_LIVE_MASTODON_URL, AGORA_LIVE_MASTODON_ADMIN_TOKEN, AGORA_LIVE_MASTODON_PEOPLE (>= 2 accounts) and
AGORA_LIVE_AGORA_DB_URL; runs the poller in this process.
"""
from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from agora.core import db as core_db
from agora.core import events
from agora.core import groups as core_groups
from agora.core.bridge import set_bridges
from agora.core.models import EventLog, User

Z_URL = os.environ.get("AGORA_LIVE_ZULIP_URL", "")
Z_BOT = (os.environ.get("AGORA_LIVE_ZULIP_BOT_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_BOT_KEY", ""))
Z_ADMIN = (os.environ.get("AGORA_LIVE_ZULIP_ADMIN_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_ADMIN_KEY", ""))
HOOK_EMAIL = os.environ.get("AGORA_LIVE_ZULIP_HOOK_EMAIL", "")
API = os.environ.get("AGORA_LIVE_AGORA_API_URL", "").rstrip("/")
DB_URL = os.environ.get("AGORA_LIVE_AGORA_DB_URL", "")
M_URL = os.environ.get("AGORA_LIVE_MASTODON_URL", "")
M_ADMIN = os.environ.get("AGORA_LIVE_MASTODON_ADMIN_TOKEN", "")
PEOPLE = [p.split(":", 1) for p in os.environ.get("AGORA_LIVE_MASTODON_PEOPLE", "").split(",") if ":" in p]

chat_live = pytest.mark.skipif(not (Z_URL and all(Z_BOT) and all(Z_ADMIN) and HOOK_EMAIL and API and DB_URL),
                               reason="needs the live chat engine and a reachable Agora API (see module docstring)")
feed_live = pytest.mark.skipif(not (M_URL and M_ADMIN and len(PEOPLE) >= 2 and DB_URL),
                               reason="needs the live feed engine and AGORA_LIVE_AGORA_DB_URL")


def eventually(fn: Callable[[], Any], timeout: float = 45.0, wait: float = 1.0) -> Any:
    end = time.monotonic() + timeout
    while True:
        out = fn()
        if out or time.monotonic() > end:
            return out
        time.sleep(wait)


@pytest.fixture
def live_db():
    engine = core_db.make_engine(DB_URL)
    core_db.Base.metadata.create_all(engine)  # no-op on the migrated database; covers tables of test-only modules
    core_db.set_engine(engine)
    s = core_db.session_factory()()
    yield s
    s.close()
    engine.dispose()


def _agora_user(db, name: str, **kw) -> User:
    u = User(display_name=name, email=kw.pop("email", f"{secrets.token_hex(4)}@agora-test.example"), adult_confirmed=True,
             status="active", **kw)
    db.add(u)
    db.commit()
    return u


# ---------------------------------------------------------------- chat
def _zulip_person(bridge, name: str) -> tuple[str, tuple[str, str], str]:
    """A chat-engine member we can post as: (engine id, (email, api key), full name)."""
    tag = secrets.token_hex(3)
    email, full, pw = f"{name.lower()}-{tag}@agora-test.example", f"{name} {tag}", secrets.token_urlsafe(16)
    zid = str(bridge._call("POST", "/users", data={"email": email, "full_name": full, "password": pw})["user_id"])
    r = httpx.post(f"{Z_URL}/api/v1/fetch_api_key", data={"username": email, "password": pw}, timeout=15)
    r.raise_for_status()
    return zid, (email, r.json()["api_key"]), full


def _post(auth: tuple[str, str], stream_id: str, topic: str, content: str) -> str:
    r = httpx.post(f"{Z_URL}/api/v1/messages", auth=auth, timeout=15,
                   data={"type": "stream", "to": stream_id, "topic": topic, "content": content})
    r.raise_for_status()
    return str(r.json()["id"])


def _chat_event(db, message_id: str) -> dict | None:
    db.expire_all()
    rows = db.execute(select(EventLog).where(EventLog.type == "chat.message").order_by(EventLog.created_at.desc()).limit(200)).scalars()
    hits = [r.payload for r in rows if r.payload.get("message_id") == message_id]
    return hits[0] if len(hits) == 1 else ({"duplicates": len(hits)} if hits else None)


@chat_live
def test_chat_message_reaches_agents_moderation_and_removal(live_db, monkeypatch):
    from agora.modules.bridge import inbound
    from agora.modules.bridge.zulip_client import ZulipBridge
    from agora.modules.moderation.models import Report

    db = live_db
    monkeypatch.setenv("AGORA_ZULIP_WEBHOOK_BOT_EMAIL", HOOK_EMAIL)
    bridge = ZulipBridge(Z_URL, *Z_BOT, admin_auth=Z_ADMIN)
    set_bridges(chat=bridge)
    a_z, a_auth, _ = _zulip_person(bridge, "Ann")
    b_z, b_auth, _ = _zulip_person(bridge, "Bob")
    ann, bob = _agora_user(db, "Ann", zulip_user_id=a_z), _agora_user(db, "Bob", zulip_user_id=b_z)
    mod = _agora_user(db, "Moderator")
    g = core_groups.create_group(db, f"live-events-{secrets.token_hex(3)}", ann.id, [bob.id])
    db.commit()
    cid = g.zulip_channel_id
    hook_id = str(bridge._call("GET", f"/users/{HOOK_EMAIL}")["user"]["user_id"])
    members = {str(i) for i in bridge._call("GET", f"/streams/{cid}/members")["subscribers"]}
    assert {a_z, b_z, hook_id} <= members  # the outgoing-webhook bot joined the new group channel

    # The group assistant is switched on through the running API (it creates the agent's chat account there).
    r = httpx.post(f"{API}/v1/agents/groups/{g.id}/assistant", json={"enabled": True},
                   headers={"Authorization": f"Bearer dev:{ann.id}"}, timeout=30)
    assert r.status_code == 200, r.text
    inbound.poll_chat(db)  # place the poller cursor before the test messages (first run replays nothing)
    db.commit()

    # 1. Webhook path: a member mentions the hook bot and asks the assistant; the engine calls the Agora API.
    mid = _post(a_auth, cid, "live", "@**Agora Hooks** @assistant summarize please")
    ev = eventually(lambda: _chat_event(db, mid))
    assert ev and ev.get("user_id") == ann.id and ev["group_id"] == g.id and ev["source"] == "webhook", ev
    assert "summarize please" in ev["text"] and hook_id not in ev["mentioned_user_ids"]

    def assistant_reply():
        msgs = bridge.get_messages(cid, topic="live", limit=20)
        return [m for m in msgs if int(m["id"]) > int(mid) and "[AI]" in m["content"]]

    reply = eventually(assistant_reply)
    assert reply, "the group assistant did not answer in the chat engine"

    # 2. Poller path: a plain message (no mention, so no webhook) still reaches Agora, once; the webhook one is not repeated.
    pid = _post(b_auth, cid, "live", f"plain message {secrets.token_hex(3)}")
    assert inbound.poll_chat(db) >= 1
    db.commit()
    pev = _chat_event(db, pid)
    assert pev and pev["user_id"] == bob.id and pev["group_id"] == g.id and pev["source"] == "poll", pev
    assert _chat_event(db, mid).get("source") == "webhook"  # still exactly one event for the webhook message

    # 3. Chat filter, then a moderator's "remove content" through the API deletes the real engine message.
    bad = _post(b_auth, cid, "live", "@**Agora Hooks** you should kill yourself")

    def report():
        db.expire_all()
        return db.execute(select(Report).where(Report.target_kind == "chat_message", Report.target_id == bad)).scalar_one_or_none()

    rep = eventually(report)
    assert rep and rep.target_user_id == bob.id and rep.source == "auto"
    r = httpx.post(f"{API}/v1/moderation/queue/{rep.id}/resolve", json={"action": "remove_content"},
                   headers={"Authorization": f"Bearer dev:{mod.id}:moderator"}, timeout=30)
    assert r.status_code == 200, r.text
    gone = httpx.get(f"{Z_URL}/api/v1/messages/{bad}", auth=Z_ADMIN, timeout=15)
    assert gone.status_code == 400 and "Invalid message" in gone.json().get("msg", ""), gone.text
    assert not [m for m in bridge.get_messages(cid, topic="live", limit=50) if m["id"] == bad]


# ---------------------------------------------------------------- feed
@feed_live
def test_feed_mention_and_follow_become_notifications_and_removal_deletes_status(live_db):
    from agora.modules.bridge.feed_poll import poll_feed_notifications
    from agora.modules.bridge.mastodon_client import MastodonBridge
    from agora.modules.bridge.token_store import DbTokenStore
    from agora.modules.notifications.models import NotificationItem

    db = live_db
    (a_acc, a_tok), (b_acc, b_tok) = PEOPLE[0], PEOPLE[1]
    store = DbTokenStore()
    store.set(a_acc, a_tok)
    store.set(b_acc, b_tok)
    for acc in (a_acc, b_acc):  # earlier runs may have left Agora users on these accounts
        for u in db.execute(select(User).where(User.mastodon_account_id == acc)).scalars():
            u.mastodon_account_id = None
    db.commit()
    ann, bob = _agora_user(db, "Feed Ann", mastodon_account_id=a_acc), _agora_user(db, "Feed Bob", mastodon_account_id=b_acc)
    mb = MastodonBridge(M_URL, M_ADMIN, store)
    set_bridges(social=mb)
    poll_feed_notifications(db)  # place cursors
    db.commit()

    a_acct = mb._call("GET", "/api/v1/accounts/verify_credentials", a_tok)["acct"]
    tag = secrets.token_hex(4)
    sid = mb._call("POST", "/api/v1/statuses", b_tok, data={"status": f"@{a_acct} live mention {tag}", "visibility": "unlisted"})["id"]
    mb.unfollow(b_acc, a_acc)
    mb.follow(b_acc, a_acc)

    def items():
        poll_feed_notifications(db)
        db.commit()
        rows = db.execute(select(NotificationItem).where(NotificationItem.user_id == ann.id)).scalars().all()
        kinds = {r.kind for r in rows if r.kind == "feed.follow" or tag in r.body}
        return rows if {"feed.mention", "feed.follow"} <= kinds else None

    rows = eventually(items, timeout=60, wait=2)
    assert rows, "no Agora notification for the feed mention and follow"
    mention = next(r for r in rows if r.kind == "feed.mention" and tag in r.body)
    assert mention.data.get("status_id") == str(sid) and mention.source == "feed"

    # Moderation "remove content" on the status deletes it in the feed engine (author's token).
    events.publish(db, "moderation.content_removed", {"kind": "feed_status", "target_id": str(sid), "user_id": bob.id})
    db.commit()
    assert eventually(lambda: mb.get_status(str(sid)) is None, timeout=20)
