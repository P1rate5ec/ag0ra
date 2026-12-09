"""ZulipBridge.recent_conversations / dm_members (bridge/zulip_conversations.py) against a mocked engine.
Not checked against a live engine (see the module docstring)."""
from __future__ import annotations

import base64
import json

import httpx
import pytest

from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.zulip_client import ZulipBridge

BOT, ANN, BO, CY = 1, 10, 11, 12


def _user(req) -> str:
    return base64.b64decode(req.headers["authorization"].split()[1]).decode().split(":")[0]


def _engine(seen, streams=None, dms=None, fail=None):
    streams = streams if streams is not None else {"7": "soil-lab-ab12"}

    def h(req):
        p = req.url.path
        seen.append((req.method, p, dict(req.url.params), _user(req)))
        if p.endswith("/users/me"):
            return httpx.Response(200, json={"result": "success", "user_id": BOT})
        if "/streams/" in p:
            sid = p.rsplit("/", 1)[1]
            if fail == sid:
                return httpx.Response(400, json={"result": "error", "msg": "Invalid channel ID"})
            return httpx.Response(200, json={"result": "success", "stream": {"name": streams[sid]}})
        if p.endswith("/messages"):
            narrow = json.loads(req.url.params["narrow"])
            if narrow[0]["operator"] == "stream":
                return httpx.Response(200, json={"result": "success", "messages": [
                    {"id": 100, "sender_id": BO, "sender_full_name": "Bo", "content": "hi", "timestamp": 1700000000,
                     "subject": "drafts", "flags": ["read"], "type": "stream", "stream_id": 7}]})
            return httpx.Response(200, json={"result": "success", "messages": dms or []})
        return httpx.Response(404, json={"result": "error"})
    return h


def _dm(mid, ids, sender=BO, flags=()):
    return {"id": mid, "sender_id": sender, "sender_full_name": "x", "content": "yo", "timestamp": 1700000000 + mid,
            "type": "private", "display_recipient": [{"id": i} for i in ids], "flags": list(flags)}


def test_bridge_scope_reads_only_the_given_channels_and_the_members_dms():
    seen: list = []
    dms = [_dm(200, [BOT, ANN, BO]), _dm(201, [BOT, BO, CY]), _dm(202, [BOT, ANN, BO], sender=ANN)]
    b = ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(_engine(seen, dms=dms)))
    out = b.recent_conversations(str(ANN), ["7"])
    assert out["scope"] == "bridge"
    convs = {c["conversation_id"]: c for c in out["conversations"]}
    assert set(convs) == {"7", f"dm:{BOT},{ANN},{BO}"}  # the Bo/Cy DM is dropped even if the engine returned it
    assert convs["7"]["name"] == "soil-lab-ab12" and convs["7"]["messages"][0]["read"] is None  # bot flags ignored
    assert [m["id"] for m in convs[f"dm:{BOT},{ANN},{BO}"]["messages"]] == ["200", "202"]
    gets = [s for s in seen if s[1].endswith("/messages")]
    narrows = [json.loads(s[2]["narrow"]) for s in gets]
    assert narrows[0] == [{"operator": "stream", "operand": "soil-lab-ab12"}]
    assert narrows[1] == [{"operator": "is", "operand": "dm"}, {"operator": "dm-including", "operand": ANN}]
    assert all(s[3] == "bot@z.test" for s in gets) and all(s[2]["apply_markdown"] == "false" for s in gets)


def test_member_scope_uses_the_members_key_and_read_flags():
    seen: list = []
    b = ZulipBridge("https://z.test", "bot@z.test", "key",
                    transport=httpx.MockTransport(_engine(seen, dms=[_dm(200, [BOT, ANN], flags=["read"])])))
    b.user_keys = {str(ANN): ("ann@z.test", "annkey")}  # type: ignore[attr-defined]
    out = b.recent_conversations(str(ANN), ["7"])
    assert out["scope"] == "member"
    assert all(m["read"] is True for c in out["conversations"] for m in c["messages"])
    assert {s[3] for s in seen if s[1].endswith("/messages")} == {"ann@z.test"}


def test_a_refused_channel_is_unavailable_but_an_engine_failure_raises():
    b = ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(_engine([], fail="9")))
    out = b.recent_conversations(str(ANN), ["9"])
    assert out["conversations"][0] == {"conversation_id": "9", "kind": "channel", "messages": [], "error": "unavailable"}

    def down(req):
        return httpx.Response(502, text="bad gateway")
    with pytest.raises(BridgeError):
        ZulipBridge("https://z.test", "b", "k", transport=httpx.MockTransport(down)).recent_conversations(str(ANN), ["7"])


def test_dm_members():
    b = ZulipBridge("https://z.test", "b", "k", transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert b.dm_members("dm:1,10,11") == ["1", "10", "11"]
    assert b.dm_members("7") is None and b.dm_members("dm:x") is None
