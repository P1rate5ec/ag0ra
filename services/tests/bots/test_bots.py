import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agora.core import events
from agora.core import groups as core
from agora.modules.bots import service, webhook
from agora.modules.bots.builtin import papers
from agora.modules.bots.builtin.reading import propose_slots
from tests.conftest import auth

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


@pytest.fixture
def world(db, make_user):
    a, b = make_user("Ada"), make_user("Bo")
    g = core.create_group(db, "Stats club", a.id, [b.id], "Bayesian methods", ai_policy="post")
    db.commit()
    return SimpleNamespace(a=a, b=b, g=g)


def say(db, w, user, text, topic="chat"):
    events.publish(db, "chat.message", {"message_id": "m1", "user_id": user.id, "channel_id": w.g.zulip_channel_id,
                                         "topic": topic, "text": text})
    db.flush()


def bot_msgs(chat, w):
    return [m["content"] for m in chat.messages.get(w.g.zulip_channel_id, []) if m["sender_id"] != "bridge-bot" or True][-5:]


def test_builtin_install_requires_admin_and_no_double(client, world):
    w = world
    r = client.post(f"/v1/bots/groups/{w.g.id}", json={"builtin_key": "matcher"}, headers=auth(w.b))
    assert r.status_code == 403
    assert client.post(f"/v1/bots/groups/{w.g.id}", json={"builtin_key": "matcher"}, headers=auth(w.a)).status_code == 201
    assert client.post(f"/v1/bots/groups/{w.g.id}", json={"builtin_key": "matcher"}, headers=auth(w.a)).status_code == 409
    lst = client.get(f"/v1/bots/groups/{w.g.id}", headers=auth(w.b)).json()
    assert lst[0]["handle"] == "matcher" and "built-in" in lst[0]["label"]
    assert any(d["handle"] == "arxivwatcher" for d in client.get("/v1/bots/directory", headers=auth(w.b)).json())
    assert client.delete(f"/v1/bots/groups/{w.g.id}/{lst[0]['id']}", headers=auth(w.a)).status_code == 200


def test_matcher_command(db, world, chat, monkeypatch):
    w = world
    service.install(db, w.g.id, w.a.id, None, "matcher", {})
    seen = {}

    def fake_search(db_, text, exclude_user_ids=(), limit=20):
        seen["exclude"] = set(exclude_user_ids)
        return [{"user_id": w.a.id, "score": 0.8, "why": "shared methods"}]

    import sys
    import types
    mod = types.ModuleType("agora.modules.matching.api")
    mod.search_people = fake_search
    monkeypatch.setitem(sys.modules, "agora.modules.matching.api", mod)
    say(db, w, w.b, "/match bayesian stats")
    assert {w.a.id, w.b.id} <= seen["exclude"]
    assert any("shared methods" in m["content"] for m in chat.messages[w.g.zulip_channel_id])


def test_not_installed_or_non_member_is_ignored(db, world, chat, make_user):
    w = world
    say(db, w, w.a, "/match x")
    assert w.g.zulip_channel_id not in chat.messages
    service.install(db, w.g.id, w.a.id, None, "skill_swap", {})
    outsider = make_user("Eve")
    say(db, w, outsider, "/swap list")
    assert w.g.zulip_channel_id not in chat.messages


def test_skill_swap_flow(db, world, chat, make_user):
    w = world
    service.install(db, w.g.id, w.a.id, None, "skill_swap", {})
    say(db, w, w.a, "/swap offer Python")
    say(db, w, w.a, "/swap want statistics")
    say(db, w, w.b, "@skillswap offer statistics")
    say(db, w, w.b, "/swap want python")
    say(db, w, w.b, "/swap match")
    out = chat.messages[w.g.zulip_channel_id][-1]["content"]
    assert out.startswith("Proposed teach-backs")
    from agora.modules.bots.models import SkillSwap
    swaps = db.query(SkillSwap).all()
    assert len(swaps) == 1  # each person is in one pairing per round
    s = swaps[0]
    ctx_now = datetime.now(UTC) + timedelta(days=1)
    when = ctx_now.strftime("%Y-%m-%d %H:%M")
    say(db, w, w.b if s.teacher_id == w.b.id else w.a, f"/swap schedule {s.id[-6:]} {when}")
    assert db.get(SkillSwap, s.id).status == "scheduled"
    posted = chat.messages[w.g.zulip_channel_id][-1]["content"]
    assert f"/meet/skillswap/{s.id}" in posted and "jwt" not in posted and "meet.jit.si" not in posted
    from agora.core import meetings
    j = meetings.issue(db, "skillswap", s.id, s.teacher_id)
    assert j["moderator"] and j["room"] == meetings.room_for_ref("skillswap", s.id)
    other = make_user("Outsider")
    with pytest.raises(Exception, match="meeting not found"):
        meetings.issue(db, "skillswap", s.id, other.id)
    learner = w.a if s.learner_id == w.a.id else w.b
    say(db, w, learner, f"/swap done {s.id[-6:]}")
    from agora.modules.bots.api import teach_back_reputation
    assert teach_back_reputation(db, s.teacher_id, w.g.id) == 1
    teacher = w.a if s.teacher_id == w.a.id else w.b
    say(db, w, teacher, f"/swap done {s.id[-6:]}")  # teacher cannot self-credit again
    assert teach_back_reputation(db, s.teacher_id) == 1


def test_arxiv_watcher_tick(db, world, chat, monkeypatch):
    w = world
    service.install(db, w.g.id, w.a.id, None, "arxiv_watcher", {})
    say(db, w, w.b, "/arxiv add bayesian optimisation")
    say(db, w, w.b, "/arxiv add cat:stat.ML")
    calls = []

    def fake(db_, keywords, categories, since):
        calls.append((keywords, categories))
        return [{"id": "2512.0001", "title": "A paper", "url": "https://arxiv.org/abs/2512.0001", "summary": "s"}]

    monkeypatch.setattr(papers, "fetch_papers", lambda *a, **k: fake(*a, **k))
    import agora.modules.bots.builtin.arxiv as ax
    monkeypatch.setattr(ax, "fetch_papers", papers.fetch_papers)
    assert service.run_due_ticks(db, NOW) == 1
    assert calls[0] == (["bayesian optimisation"], ["stat.ML"])
    assert service.run_due_ticks(db, NOW + timedelta(hours=1)) == 0  # not due
    assert service.run_due_ticks(db, NOW + timedelta(hours=7)) == 0  # due but nothing new (deduped)
    assert "A paper" in chat.messages[w.g.zulip_channel_id][-1]["content"]


def test_paper_of_the_day(db, world, chat, monkeypatch):
    w = world
    service.install(db, w.g.id, w.a.id, None, "paper_of_the_day", {"topics": ["bayes"]})
    import agora.modules.bots.builtin.paper as pp
    monkeypatch.setattr(pp, "fetch_papers", lambda db_, kw, cats, since: [{"id": "x1", "title": "T", "url": "u", "summary": ""}])
    say(db, w, w.a, "/paper")
    assert "Paper of the day" in chat.messages[w.g.zulip_channel_id][-1]["content"]
    say(db, w, w.a, "/paper")
    assert "No new paper" in chat.messages[w.g.zulip_channel_id][-1]["content"]


def test_reading_group_propose_vote_confirm_remind(db, world, chat, make_user):
    w = world
    service.install(db, w.g.id, w.a.id, None, "reading_group", {})
    now = datetime.now(UTC)
    say(db, w, w.a, "/rg propose Attention is all you need")
    assert "1." in chat.messages[w.g.zulip_channel_id][-1]["content"]
    say(db, w, w.b, "/rg vote 2")
    say(db, w, w.b, "/rg confirm")
    assert "Only the proposer" in chat.messages[w.g.zulip_channel_id][-1]["content"]
    say(db, w, w.a, "/rg confirm")
    assert "Confirmed" in chat.messages[w.g.zulip_channel_id][-1]["content"]
    from agora.modules.bots.models import BotInstall
    inst = db.query(BotInstall).one()
    posted = chat.messages[w.g.zulip_channel_id][-1]["content"]
    assert f"/meet/readinggroup/{inst.id}" in posted and "jwt" not in posted
    from agora.core import meetings
    assert meetings.issue(db, "readinggroup", inst.id, w.a.id)["moderator"] is True  # proposer
    outsider = make_user("Outsider")
    with pytest.raises(Exception, match="meeting not found"):
        meetings.issue(db, "readinggroup", inst.id, outsider.id)
    when = datetime.fromisoformat(inst.state["poll"]["when"])
    assert when > now
    assert service.run_due_ticks(db, when - timedelta(minutes=30)) == 1
    assert "Reminder" in chat.messages[w.g.zulip_channel_id][-1]["content"]


def test_propose_slots_respects_timezones():
    from zoneinfo import ZoneInfo
    zones = {"a": ZoneInfo("Europe/London"), "b": ZoneInfo("Asia/Tokyo")}
    slots = propose_slots(zones, NOW)
    assert len(slots) == 3
    for t in slots:
        assert t.tzinfo is not None
    assert len({t.date() for t in slots}) == 3


def _register(client, user, **kw):
    body = {"name": "Helper", "webhook_url": "https://bots.example.org/hook", "commands": ["help"], **kw}
    return client.post("/v1/bots", json=body, headers=auth(user))


def test_register_validates_url_and_hides_secrets(client, make_user, chat):
    u = make_user()
    for bad in ("http://example.org/x", "https://localhost/x", "https://127.0.0.1/x", "https://10.0.0.5/x", "https://u:p@example.org/"):
        assert _register(client, u, webhook_url=bad).status_code == 400, bad
    r = _register(client, u)
    assert r.status_code == 201 and r.json()["webhook_secret"]
    assert chat.called("create_bot")
    mine = client.get("/v1/bots/mine", headers=auth(u)).json()
    assert "webhook_secret" not in mine[0] and "api_key" not in json.dumps(mine)
    assert _register(client, u).status_code == 409  # name taken
    assert _register(client, u, name="Matcher").status_code == 409  # reserved
    agent = make_user(is_agent=True, owner_user_id=u.id)
    assert _register(client, agent, name="Other").status_code == 403


def test_third_party_webhook_signed_and_labelled(client, db, world, chat):
    w = world
    r = _register(client, w.a, is_public=True)
    secret, bot_id = r.json()["webhook_secret"], r.json()["id"]
    fake = webhook.FakeWebhookClient(reply={"reply": "hello there"})
    webhook.set_webhook_client(fake)
    try:
        assert client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id}, headers=auth(w.b)).status_code == 403
        assert client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id}, headers=auth(w.a)).status_code == 201
        db.expire_all()
        say(db, w, w.b, "just chatting")  # not addressed: no delivery
        assert fake.sent == []
        say(db, w, w.b, "@helper what is a prior?")
        say(db, w, w.b, "/help me")
        assert len(fake.sent) == 2
        _url, body, headers = fake.sent[0]
        assert webhook.verify(secret, headers["X-Agora-Timestamp"], body, headers["X-Agora-Signature"])
        assert json.loads(body)["message"]["sender"]["display_name"] == "Bo"
        assert json.loads(fake.sent[1][1])["command"] == "help"
        last = chat.messages[w.g.zulip_channel_id][-1]["content"]
        assert last == "[Third-party bot: Helper] hello there"
        # AI policy read: bots may listen but not post
        core.get_group(db, w.g.id).ai_policy = "read"
        n = len(chat.messages[w.g.zulip_channel_id])
        say(db, w, w.b, "@helper again")
        assert len(chat.messages[w.g.zulip_channel_id]) == n and len(fake.sent) == 3
    finally:
        webhook.set_webhook_client(None)


def test_third_party_rate_limit_and_humans_only(client, db, world, chat):
    w = world
    bot_id = _register(client, w.a, is_public=True).json()["id"]
    fake = webhook.FakeWebhookClient(reply=None)
    webhook.set_webhook_client(fake)
    try:
        client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id, "config": {"receive_all": True}}, headers=auth(w.a))
        db.expire_all()
        for i in range(25):
            say(db, w, w.b, f"msg {i}")
        assert len(fake.sent) == 20
        g2 = core.create_group(db, "Humans", w.a.id, [], ai_policy="humans_only")
        db.commit()
        assert client.post(f"/v1/bots/groups/{g2.id}", json={"bot_id": bot_id}, headers=auth(w.a)).status_code == 403
    finally:
        webhook.set_webhook_client(None)


def test_private_bot_needs_owner_in_group_and_agents_do_not_trigger(client, db, world, chat, make_user):
    w = world
    stranger = make_user("Zed")
    bot_id = _register(client, stranger).json()["id"]
    assert client.post(f"/v1/bots/groups/{w.g.id}", json={"bot_id": bot_id}, headers=auth(w.a)).status_code == 404
    service.install(db, w.g.id, w.a.id, None, "skill_swap", {})
    agent = make_user("AI", is_agent=True, owner_user_id=w.a.id)
    core.add_member(db, w.g.id, agent.id)
    say(db, w, agent, "/swap list")
    assert w.g.zulip_channel_id not in chat.messages


def test_secrets_encrypted_at_rest(client, db, make_user):
    u = make_user()
    r = _register(client, u).json()
    from agora.modules.bots.models import Bot
    b = db.get(Bot, r["id"])
    assert r["webhook_secret"] not in b.webhook_secret_enc and b.api_key_enc and "key_" not in b.api_key_enc
