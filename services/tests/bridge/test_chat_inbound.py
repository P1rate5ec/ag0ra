"""Chat engine -> Agora through the real webhook route and the poller: agents, bots, moderation, notifications."""
import pytest

from agora.core import events
from agora.core import groups as core
from agora.core.bridge import FakeChatBridge, set_bridges
from agora.core.config import get_settings
from agora.core.models import EventLog
from agora.modules.agents import assistant
from agora.modules.agents import runtime as rt
from agora.modules.bots import service as bots
from agora.modules.bridge import inbound
from agora.modules.moderation.models import Report
from agora.modules.notifications.models import NotificationItem
from tests.agents.chat_helpers import post as chat_post

TOKEN = "engine-generated-token"
URL = "/v1/bridge/zulip/events"
_n = {"id": 100}


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_WEBHOOK_TOKEN", f"old-token, {TOKEN}")


def zmsg(sender, channel=None, content="hi", rendered=None, dm_with=(), topic="general"):
    _n["id"] += 1
    m = {"id": _n["id"], "sender_id": int(sender.zulip_user_id), "sender_email": f"{sender.zulip_user_id}@z",
         "subject": topic, "content": content, "timestamp": 1}
    if rendered is not None:
        m["rendered_content"] = rendered
    if dm_with:
        m |= {"type": "private", "display_recipient": [{"id": int(sender.zulip_user_id)}] + [{"id": int(u.zulip_user_id)} for u in dm_with]}
    else:
        m |= {"type": "stream", "stream_id": channel}
    return m


def post(client, msg, token=TOKEN):
    return client.post(URL, json={"token": token, "bot_email": "agora-hook-bot@z", "trigger": "mention", "message": msg})


_seen: list[dict] = []


@pytest.fixture(autouse=True)
def _capture_chat_events():
    """In-process subscribers get the full payload; the persisted event_log row is minimized (OPSEC P0-1)."""
    _seen.clear()

    def grab(_db, payload):
        _seen.append(payload)

    events.subscribe("chat.message")(grab)
    yield
    events._handlers["chat.message"].remove(grab)


def chat_events(db):
    return list(_seen)


def persisted_chat_events(db):
    return [e.payload for e in db.query(EventLog).filter(EventLog.type == "chat.message").order_by(EventLog.created_at)]


@pytest.fixture
def world(db, make_user):
    a, b = make_user("Ann", zulip_user_id="11"), make_user("Bob", zulip_user_id="12")
    g = core.create_group(db, "Bio group", a.id, [b.id], ai_policy="post")
    db.commit()
    return a, b, g


def test_token_is_the_dedicated_setting(client, world):
    a, _b, g = world
    assert post(client, zmsg(a, g.zulip_channel_id), token=get_settings().internal_webhook_secret).status_code == 401
    assert post(client, zmsg(a, g.zulip_channel_id), token="nope").status_code == 401
    r = post(client, zmsg(a, g.zulip_channel_id), token="old-token")
    assert r.status_code == 200 and r.json()["published"] is True and r.json()["response_not_required"] is True


def test_one_schema_with_agora_ids(client, db, world):
    a, b, g = world
    rendered = '<p>hey <span class="user-mention" data-user-id="12">@Bob</span> and <span class="user-mention silent" data-user-id="11">@Ann</span></p>'
    post(client, zmsg(a, g.zulip_channel_id, content="hey @**Bob** and @_**Ann**", rendered=rendered, topic="t1"))
    ev = chat_events(db)[-1]
    assert ev["user_id"] == a.id and ev["group_id"] == g.id and ev["channel_id"] == g.zulip_channel_id
    assert ev["text"] == "hey @Bob and @Ann" and ev["topic"] == "t1" and not ev["is_dm"] and ev["source"] == "webhook"
    assert ev["mentioned_user_ids"] == [a.id, b.id] and ev["recipient_user_ids"] == [b.id]
    assert "sender_user_id" not in ev and "content" not in ev
    post(client, zmsg(b, dm_with=[a], content="private"))
    dm = chat_events(db)[-1]
    assert dm["is_dm"] and dm["conversation_id"] == "dm:11,12" and dm["group_id"] is None and dm["recipient_user_ids"] == [a.id]
    stored = persisted_chat_events(db)
    assert len(stored) == 2 and stored[-1] == {"message_id": dm["message_id"], "group_id": None, "source": "webhook"}
    assert "private" not in str(stored) and "hey" not in str(stored) and "dm:" not in str(stored)


def test_markdown_mentions_without_rendered_content(db, world):
    a, b, g = world
    ev = inbound.normalize_chat_message(db, zmsg(a, g.zulip_channel_id, content="ping @**Bob** and @**Someone|99**"), "poll")
    assert ev["recipient_user_ids"] == [b.id] and ev["text"].startswith("ping @**Bob**")


def test_own_bot_and_duplicates_are_skipped(client, db, world):
    a, _b, g = world
    m = zmsg(a, g.zulip_channel_id)
    assert post(client, m).json()["published"] is True
    assert post(client, m).json()["published"] is False  # the engine retries, or the poller saw it first
    own = zmsg(a, g.zulip_channel_id) | {"sender_email": "agora-hook-bot@z"}
    assert post(client, own).json()["published"] is False
    assert len(chat_events(db)) == 1 and len(persisted_chat_events(db)) == 1


def test_mention_reaches_group_assistant(client, db, world, chat, fake_llm, monkeypatch):
    # Needs the agents module on (core.release): at launch it is off and the assistant does not answer (tests/release).
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    a, _b, g = world
    assistant.set_assistant(db, g.id, a.id, True)
    agent = assistant.get_assistant(db, g.id)
    bot_z = rt.agent_user(db, agent).zulip_user_id
    agent_name = rt.agent_user(db, agent).display_name
    rt.get_settings_row(db, a.id).ai_opt_in = True  # review safety #5: AI reads only senders who opted in
    db.commit()
    chat_post(chat, g.zulip_channel_id, "t1", a, "We read Smith 2020 today")  # a member's message (N9 consent)
    fake_llm.responses.append("Summary: Smith 2020")
    rendered = f'<p><span class="user-mention" data-user-id="{bot_z}">@{agent_name}</span> summarize</p>'
    post(client, zmsg(a, g.zulip_channel_id, content=f"@**{agent_name}** summarize", rendered=rendered, topic="t1"))
    posted = chat.called("send_channel_message")[-1]
    assert posted[0][1] == "t1" and posted[0][2].startswith(rt.AI_LABEL) and "Summary: Smith 2020" in posted[0][2]
    fake_llm.responses.append("42")
    post(client, zmsg(a, g.zulip_channel_id, content="@assistant what is life?", topic="t1"))
    assert "42" in chat.called("send_channel_message")[-1][0][2]


def test_command_reaches_bot(client, db, world, chat, monkeypatch):
    # Needs the bots module on (core.release): at launch it is off and bot commands are not handled (tests/release).
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    a, _b, g = world
    bots.install(db, g.id, a.id, None, "skill_swap", {})
    db.commit()
    post(client, zmsg(a, g.zulip_channel_id, content="/swap offer R programming", rendered="<p>/swap offer R programming</p>"))
    assert any("Noted: you offer R programming" in m["content"] for m in chat.messages[g.zulip_channel_id])


def test_filter_flags_chat_message(client, db, world):
    a, _b, g = world
    m = zmsg(a, g.zulip_channel_id, content="you should kill yourself")
    post(client, m)
    rep = db.query(Report).one()
    assert (rep.target_kind, rep.target_id, rep.target_user_id, rep.source) == ("chat_message", str(m["id"]), a.id, "auto")


def test_mention_and_dm_become_notifications(client, db, world):
    a, b, g = world
    rendered = '<p><span class="user-mention" data-user-id="12">@Bob</span> look</p>'
    post(client, zmsg(a, g.zulip_channel_id, content="@**Bob** look", rendered=rendered))
    items = db.query(NotificationItem).filter_by(user_id=b.id).all()
    assert len(items) == 1 and items[0].kind == "chat.message" and items[0].body == ""  # third-pass N12: reference only, no text
    assert not db.query(NotificationItem).filter_by(user_id=a.id).all()


class PollingChat(FakeChatBridge):
    """The fake plus the real bridge's poller methods (engine message dicts, oldest first)."""

    def __init__(self):
        super().__init__()
        self.engine: list[dict] = []

    def bot_user_id(self):
        return "1"

    def messages_after(self, anchor_id, limit=200):
        if anchor_id is None:
            return self.engine[-1:]
        return [m for m in self.engine if int(m["id"]) > int(anchor_id)][:limit]


def test_poller_publishes_new_messages_once(client, db, world):
    a, _b, g = world
    pc = PollingChat()
    set_bridges(chat=pc)
    pc.engine.append(zmsg(a, g.zulip_channel_id, content="old history"))
    assert inbound.poll_chat(db) == 0  # first run only places the cursor
    seen_by_hook = zmsg(a, g.zulip_channel_id, content="also mentioned the hook bot")
    pc.engine += [zmsg(a, g.zulip_channel_id, content="new one"), seen_by_hook,
                  zmsg(a, g.zulip_channel_id) | {"sender_id": 1}]  # the bridge bot's own post
    db.commit()
    post(client, seen_by_hook)
    db.expire_all()
    assert inbound.poll_chat(db) == 1
    db.commit()
    texts = [e["text"] for e in chat_events(db)]
    assert texts == ["also mentioned the hook bot", "new one"]
    assert inbound.poll_chat(db) == 0


def test_poller_skips_fake_bridge(db):
    assert inbound.poll_chat(db) == 0


def test_moderation_removal_deletes_engine_copies(client, db, world, chat, social):
    from agora.modules.moderation import service
    from tests.conftest import auth

    a, b, g = world
    mod = b
    mid = chat.send_channel_message(g.zulip_channel_id, "t", "bad words")
    sid = social.post_status(a.mastodon_account_id, "bad post")
    r1 = service.create_report(db, None, "chat_message", mid, "other", "x", target_user_id=a.id, source="auto")
    r2 = service.create_report(db, None, "feed_status", sid, "other", "x", target_user_id=a.id, source="auto")
    db.commit()
    for rid in (r1.id, r2.id):
        r = client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod, "moderator"), json={"action": "remove_content"})
        assert r.status_code == 200, r.text
    assert chat.called("delete_message") == [((mid,), {})]
    assert social.called("delete_status") == [((sid, a.mastodon_account_id), {})]
    assert not any(m["id"] == mid for m in chat.messages[g.zulip_channel_id]) and social.get_status(sid) is None


def test_removal_failure_is_retried_until_the_engine_confirms(db, world, monkeypatch, chat):
    """Audit M12: an engine outage leaves a pending outbox row (not a one-shot event); the next run converges."""
    from agora.core import sideeffects
    from agora.modules.bridge.handlers import REMOVE_CONTENT

    a, _b, _g = world
    real = chat.delete_message

    def boom(_mid):
        raise RuntimeError("engine down")

    monkeypatch.setattr(chat, "delete_message", boom)
    events.publish(db, "moderation.content_removed", {"kind": "chat_message", "target_id": "5", "user_id": a.id})
    events.publish(db, "moderation.content_removed", {"kind": "chat_message", "target_id": "5", "user_id": a.id})
    assert sideeffects.drain(db)["retry"] == 1  # one row (deduplicated by key), failed once, still pending
    row = db.query(sideeffects.SideEffect).filter_by(kind=REMOVE_CONTENT).one()
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "RuntimeError"
    monkeypatch.setattr(chat, "delete_message", real)
    assert sideeffects.drain(db)["done"] == 1
    assert chat.called("delete_message") == [(("5",), {})]
    assert db.query(sideeffects.SideEffect).filter_by(kind=REMOVE_CONTENT).one().status == "done"