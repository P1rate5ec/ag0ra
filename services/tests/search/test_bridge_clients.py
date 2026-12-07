"""The real chat/feed clients' search methods, against httpx.MockTransport (no network)."""
import base64
import json

import httpx

from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore
from agora.modules.bridge.zulip_client import ZulipBridge


def test_zulip_search_uses_the_members_own_key_or_nothing():
    seen = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"result": "success", "messages": [
            {"id": 7, "sender_id": 3, "sender_full_name": "Ann", "content": "kelp", "timestamp": 1, "subject": "t",
             "type": "stream", "stream_id": 42},
            {"id": 8, "sender_id": 3, "sender_full_name": "Ann", "content": "kelp dm", "timestamp": 2, "type": "private",
             "display_recipient": [{"id": 5}, {"id": 3}]}]})

    b = ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(h))
    assert b.search_messages("5", "kelp") == [] and seen == []  # no key: never search as the bridge bot
    b.user_keys = {"5": ("me@z.test", "mykey")}
    out = b.search_messages("5", "kelp", 10)
    req = seen[0]
    assert req.url.path == "/api/v1/messages"
    assert json.loads(req.url.params["narrow"]) == [{"operator": "search", "operand": "kelp"}]
    assert base64.b64decode(req.headers["authorization"].split()[1]).decode() == "me@z.test:mykey"
    assert [m["conversation_id"] for m in out] == ["dm:3,5", "42"]  # newest first


def test_mastodon_search_statuses_prefers_member_token():
    seen = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"statuses": [
            {"id": "1", "account": {"id": "a1"}, "content": "<p>kelp</p>", "visibility": "unlisted"}]})

    store = InMemoryTokenStore()
    store.set("a9", "USER")
    mb = MastodonBridge("https://f.test", "ADMIN", store, transport=httpx.MockTransport(h))
    out = mb.search_statuses("kelp", 5, account_id="a9")
    assert out[0]["text"] == "kelp" and out[0]["visibility"] == "unlisted"
    assert seen[0].url.path == "/api/v2/search" and seen[0].url.params["type"] == "statuses"
    assert seen[0].headers["authorization"] == "Bearer USER"
    mb.search_statuses("kelp", 5)
    assert seen[1].headers["authorization"] == "Bearer ADMIN"
