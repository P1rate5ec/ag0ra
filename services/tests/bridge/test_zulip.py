import json
from urllib.parse import parse_qs

import httpx
import pytest

from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.zulip_client import ZulipBridge


def make(handler):
    return ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(handler))


def form(req):
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


def test_create_user_and_auth():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"result": "success", "user_id": 42})

    assert make(h).create_user("a@x.org", "Ann") == "42"
    assert seen[0].url.path == "/api/v1/users"
    assert seen[0].headers["authorization"].startswith("Basic ")
    f = form(seen[0])
    assert f["email"] == "a@x.org" and len(f["password"]) > 20


def test_create_user_existing_is_idempotent():
    def h(req):
        if req.method == "POST":
            return httpx.Response(400, json={"result": "error", "msg": "Email already in use"})
        return httpx.Response(200, json={"result": "success", "user": {"user_id": 7}})

    assert make(h).create_user("a@x.org", "Ann") == "7"


def test_dm_channel_flow():
    log = []

    def h(req):
        log.append((req.method, req.url.path, form(req) if req.content else dict(req.url.params)))
        p = req.url.path
        if p.endswith("/users/me"):
            return httpx.Response(200, json={"result": "success", "user_id": 1})
        if p.endswith("/get_stream_id"):
            return httpx.Response(200, json={"result": "success", "stream_id": 9})
        if p.endswith("/messages") and req.method == "GET":
            return httpx.Response(200, json={"result": "success", "messages": [
                {"id": 5, "sender_id": 2, "sender_full_name": "Bo", "content": "hi", "timestamp": 1, "subject": "t"}]})
        if p.endswith("/messages"):
            return httpx.Response(200, json={"result": "success", "id": 55})
        return httpx.Response(200, json={"result": "success", "stream": {"name": "grp"}})

    b = make(h)
    conv = b.open_dm(["3", "2"], "hello")
    assert conv == "dm:1,2,3"
    assert b.send_dm(conv, "again") == "55"
    cid = b.create_private_channel("grp", ["2"], "d")
    assert cid == "9"
    b.add_channel_members(cid, ["3"])
    b.remove_channel_members(cid, ["3"])
    assert b.send_channel_message(cid, "topic", "x", as_bot="unknown-bot") == "55"
    sent = [e for e in log if e[0] == "POST" and e[1].endswith("/messages")][-1][2]
    assert sent["content"].startswith("**[unknown-bot]**")  # AI label kept even without a bot key
    assert json.loads(sent["to"]) == 9 or sent["to"] == "9"
    msgs = b.get_messages(cid, topic="t")
    assert msgs[0]["id"] == "5" and msgs[0]["sender_name"] == "Bo" and msgs[0]["topic"] == "t"
    assert b.get_messages(conv)[0]["content"] == "hi"
    sub = next(e for e in log if e[0] == "POST" and e[1].endswith("/subscriptions"))[2]
    assert sub["invite_only"] == "true"


def test_bot_and_deactivate():
    def h(req):
        if req.method == "POST" and req.url.path.endswith("/bots"):
            return httpx.Response(200, json={"result": "success", "user_id": 11, "api_key": "k", "email": "b-bot@z.test"})
        return httpx.Response(200, json={"result": "success"})

    b = make(h)
    bot = b.create_bot("5", "Helper", "helper")
    assert bot == {"user_id": "11", "email": "b-bot@z.test", "api_key": "k"}
    assert b.bot_keys["11"] == ("b-bot@z.test", "k")
    b.update_profile("5", {"display_name": "New"})
    b.deactivate_user("5")
    b.reactivate_user("5")
    b.set_muted("5", "6", True)


def test_private_channel_includes_bridge_bot_and_never_removes_it():
    log = []

    def h(req):
        log.append((req.method, req.url.path, form(req) if req.content else {}))
        if req.url.path.endswith("/users/me"):
            return httpx.Response(200, json={"result": "success", "user_id": 1})
        if req.url.path.endswith("/get_stream_id"):
            return httpx.Response(200, json={"result": "success", "stream_id": 9})
        return httpx.Response(200, json={"result": "success"})

    b = make(h)
    b.create_private_channel("grp", ["2", "3"])
    sub = next(e for e in log if e[0] == "POST" and e[1].endswith("/subscriptions"))[2]
    assert json.loads(sub["principals"]) == [1, 2, 3]  # private channels are invisible to non-subscribers
    b.remove_channel_members("9", ["1"])
    assert not [e for e in log if e[0] == "DELETE"]


def test_create_bot_uses_admin_credentials_and_fetches_email():
    seen = []

    def h(req):
        seen.append((req.method, req.url.path, req.headers["authorization"]))
        if req.method == "POST" and req.url.path.endswith("/bots"):
            return httpx.Response(200, json={"result": "success", "user_id": 11, "api_key": "k"})
        if req.url.path.endswith("/users/11"):
            return httpx.Response(200, json={"result": "success", "user": {"email": "h-bot@z.test"}})
        return httpx.Response(200, json={"result": "success"})

    b = ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(h),
                    admin_auth=("admin@z.test", "akey"))
    assert b.create_bot(None, "Helper", "h")["email"] == "h-bot@z.test"
    post = next(s for s in seen if s[0] == "POST")
    assert post[2] != next(s for s in seen if s[1].endswith("/users/11"))[2]  # /bots with the human admin's key


def test_webhook_bot_joins_new_channels_and_poller_params(monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_WEBHOOK_BOT_EMAIL", "hook-bot@z.test")
    seen = []

    def h(req):
        seen.append(req)
        p = req.url.path
        if p == "/api/v1/users/me":
            return httpx.Response(200, json={"result": "success", "user_id": 1})
        if p == "/api/v1/users/hook-bot@z.test":
            return httpx.Response(200, json={"result": "success", "user": {"user_id": 77}})
        if p == "/api/v1/get_stream_id":
            return httpx.Response(200, json={"result": "success", "stream_id": 9})
        if p == "/api/v1/messages":
            return httpx.Response(200, json={"result": "success", "messages": [{"id": 5}]})
        return httpx.Response(200, json={"result": "success"})

    zb = make(h)
    assert zb.create_private_channel("G", ["3"]) == "9"
    sub = next(r for r in seen if r.url.path == "/api/v1/users/me/subscriptions")
    assert json.loads(form(sub)["principals"]) == [1, 3, 77]
    assert zb.subscribe_webhook_bot(["9", ""]) == 1
    assert json.loads(form(seen[-1])["principals"]) == [77]
    assert zb.messages_after("40") == [{"id": 5}]
    q = seen[-1].url.params
    assert (q["anchor"], q["num_after"], q["include_anchor"], q["apply_markdown"]) == ("40", "200", "false", "true")
    zb.messages_after(None)
    assert seen[-1].url.params["anchor"] == "newest"
    assert zb.bot_user_id() == "1"


def test_create_bot_retries_a_taken_name():
    names = []

    def h(req):
        if req.url.path == "/api/v1/bots" and req.method == "POST":
            names.append(form(req)["full_name"])
            if len(names) == 1:
                return httpx.Response(400, json={"result": "error", "msg": "Name is already in use."})
            return httpx.Response(200, json={"result": "success", "user_id": 50, "api_key": "k"})
        return httpx.Response(200, json={"result": "success", "user": {"email": "ga-abc123-bot@z.test"}})

    out = make(h).create_bot(None, "Group Assistant (AI)", "group-assistant-abc123")
    assert names == ["Group Assistant (AI)", "Group Assistant (AI) [abc123]"] and out["user_id"] == "50"


def test_channel_name_fits_engine_limit_and_is_unique():
    from agora.modules.bridge.zulip_client import channel_name

    long = "Paper: " + "Attention Is All You Need, again and again " * 5
    a, b = channel_name(long), channel_name(long)
    assert len(a) <= 60 and len(b) <= 60 and a != b
    assert a.startswith("paper-attention-is-all-you-need")
    assert channel_name("Interview: Zoë / Ünïcode lab", "abcd1234") == "interview-zoe-unicode-lab-abcd1234"
    assert channel_name("!!!", "00000000") == "group-00000000"


def test_private_channel_uses_engine_name_and_refuses_existing():
    subs = []

    def h(req):
        p = req.url.path
        if p.endswith("/users/me"):
            return httpx.Response(200, json={"result": "success", "user_id": 1})
        if p.endswith("/subscriptions"):
            subs.append(form(req))
            existed = len(subs) > 1
            return httpx.Response(200, json={"result": "success", "subscribed": {},
                                             "already_subscribed": {"1": ["x"]} if existed else {}})
        if p.endswith("/get_stream_id"):
            return httpx.Response(200, json={"result": "success", "stream_id": 9})
        return httpx.Response(200, json={"result": "success"})

    b = make(h)
    title = "Team: " + "x" * 120
    assert b.create_private_channel(title, ["2"], "about") == "9"
    sub = json.loads(subs[0]["subscriptions"])[0]
    assert len(sub["name"]) <= 60 and sub["name"].startswith("team-xxx")
    assert sub["description"].startswith(title) and sub["description"].endswith(": about")
    with pytest.raises(BridgeError):
        b.create_private_channel(title, ["2"])
