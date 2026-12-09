"""Member-bot direct messages opened through Agora, and how chat-engine mentions address bots."""
import json
from types import SimpleNamespace

import pytest

from agora.core import events
from agora.core import groups as core
from agora.modules.bots import service, webhook
from agora.modules.bots.mentions import addressed_bot
from tests.conftest import auth


@pytest.fixture
def world(db, make_user):
    a, b = make_user("Ada"), make_user("Bo")
    g = core.create_group(db, "Stats club", a.id, [b.id], "Bayesian methods", ai_policy="post")
    db.commit()
    return SimpleNamespace(a=a, b=b, g=g)


@pytest.fixture
def hook():
    fake = webhook.FakeWebhookClient(reply={"reply": "hi from the bot"})
    webhook.set_webhook_client(fake)
    yield fake
    webhook.set_webhook_client(None)


def _register(client, user, **kw):
    body = {"name": "Helper", "webhook_url": "https://bots.example.org/hook", "commands": ["help"], **kw}
    return client.post("/v1/bots", json=body, headers=auth(user))


def dm_say(db, user, cid, text, mid="dm1"):
    events.publish(db, "chat.message", {"message_id": mid, "user_id": user.id, "group_id": None, "channel_id": None,
                                         "conversation_id": cid, "is_dm": True, "topic": None, "text": text})
    db.flush()


def test_open_dm_is_idempotent_and_contains_member_bot_only(client, db, world, chat):
    w = world
    bot_id = _register(client, w.a, is_public=True).json()["id"]
    r1 = client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b))
    assert r1.status_code == 200 and r1.json()["created"] is True
    r2 = client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b))
    assert r2.json()["conversation_id"] == r1.json()["conversation_id"] and r2.json()["created"] is False
    calls = chat.called("open_dm")
    assert len(calls) == 1  # opened once
    from agora.modules.bots.models import Bot
    bot = db.get(Bot, bot_id)
    assert sorted(calls[0][0][0]) == sorted([w.b.zulip_user_id, bot.zulip_bot_user_id])  # the bridge bot adds itself
    assert "third-party" in calls[0][0][1]
    assert [d["bot"]["id"] for d in client.get("/v1/bots/dms", headers=auth(w.b)).json()] == [bot_id]


def test_private_bot_needs_shared_group_and_blocks_hide_it(client, db, world, chat, make_user, monkeypatch):
    w = world
    bot_id = _register(client, w.a).json()["id"]  # private
    outsider = make_user("Eve")
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(outsider)).status_code == 404
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b)).status_code == 404  # not installed anywhere yet
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.a)).status_code == 200  # the owner may
    assert client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id}, headers=auth(w.a)).status_code == 201
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b)).status_code == 200  # installed in Bo's group
    agent = make_user("AI", is_agent=True, owner_user_id=w.b.id)
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(agent)).status_code == 403
    import agora.modules.moderation.api as mod
    monkeypatch.setattr(mod, "is_blocked", lambda db_, x, y: {x, y} == {w.a.id, w.b.id})
    assert client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b)).status_code == 404


def test_dm_routed_to_third_party_bot_and_reply_in_dm(client, db, world, chat, hook, make_user):
    w = world
    r = _register(client, w.a, is_public=True).json()
    secret, bot_id = r["webhook_secret"], r["id"]
    cid = client.post(f"/v1/bots/{bot_id}/dm", headers=auth(w.b)).json()["conversation_id"]
    db.expire_all()
    dm_say(db, w.b, cid, "/help priors please")
    dm_say(db, w.b, cid, "just a question", mid="dm2")
    assert len(hook.sent) == 2
    _url, body, headers = hook.sent[0]
    assert webhook.verify(secret, headers["X-Agora-Timestamp"], body, headers["X-Agora-Signature"])
    sent = json.loads(body)
    assert sent["direct_message"] is True and sent["group"] is None
    assert sent["command"] == "help" and sent["args"] == "priors please"
    assert json.loads(hook.sent[1][1])["command"] is None
    assert chat.messages[cid][-1]["content"] == "[Third-party bot: Helper] hi from the bot"
    assert chat.called("send_dm")[-1][1]["as_bot"].startswith("helper")
    # someone else's message in that conversation id, an agent, or an unknown DM: not routed
    other = make_user("Cy")
    dm_say(db, other, cid, "/help", mid="dm3")
    dm_say(db, w.b, "dm:999", "/help", mid="dm4")
    assert len(hook.sent) == 2
    # a disabled bot stops answering
    client.patch(f"/v1/bots/{bot_id}", json={"status": "disabled"}, headers=auth(w.a))
    db.expire_all()
    dm_say(db, w.b, cid, "/help", mid="dm5")
    assert len(hook.sent) == 2


def test_dm_with_builtin_bot_explains_where_it_works(client, db, world, chat):
    w = world
    inst = service.install(db, w.g.id, w.a.id, None, "matcher", {})
    db.commit()
    cid = client.post(f"/v1/bots/{inst.bot_id}/dm", headers=auth(w.b)).json()["conversation_id"]
    db.expire_all()
    dm_say(db, w.b, cid, "@**Matcher** /match stats")
    last = chat.messages[cid][-1]["content"]
    assert "/match" in last and "Stats club" in last


@pytest.mark.parametrize("text,rest", [
    ("@helper what is a prior?", "what is a prior?"),
    ("@**Helper** what is a prior?", "what is a prior?"),
    ("@**Helper|42** what is a prior?", "what is a prior?"),
    ("@_**Helper** what is a prior?", "what is a prior?"),
    ("@**Helper [a1b2c3]** what is a prior?", "what is a prior?"),
    ("@Helper what is a prior?", "what is a prior?"),
    ("@Paper of the Day: today", "today"),
    ("@**Paper of the Day**", ""),
])
def test_mention_forms(text, rest):
    bots = [SimpleNamespace(name="Helper", handle="helper", zulip_bot_user_id="42"),
            SimpleNamespace(name="Paper of the Day", handle="paperoftheday", zulip_bot_user_id="7")]
    hit = addressed_bot(text, bots)  # type: ignore[arg-type]
    assert hit is not None and hit[1] == rest


def test_mention_non_bots_not_matched():
    bots = [SimpleNamespace(name="Helper", handle="helper", zulip_bot_user_id="42")]
    for text in ("@**Bo** hi", "@Helperish hi", "hello @helper", "@**Someone|9** hi"):
        assert addressed_bot(text, bots) is None, text  # type: ignore[arg-type]


def test_engine_mention_reaches_group_bot(client, db, world, chat, hook):
    w = world
    bot_id = _register(client, w.a, is_public=True).json()["id"]
    client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id}, headers=auth(w.a))
    db.expire_all()
    events.publish(db, "chat.message", {"message_id": "m9", "user_id": w.b.id, "channel_id": w.g.zulip_channel_id,
                                         "topic": "chat", "text": "@**Helper** help me"})
    db.flush()
    assert len(hook.sent) == 1 and json.loads(hook.sent[0][1])["command"] == "help"
