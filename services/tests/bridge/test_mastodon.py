import httpx
import pytest

from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.mastodon_client import MastodonBridge, html_to_text
from agora.modules.bridge.token_store import DbTokenStore, InMemoryTokenStore


def make(handler, store=None):
    return MastodonBridge("https://m.test", "ADMIN", store or InMemoryTokenStore(), transport=httpx.MockTransport(handler))


STATUS = {"id": "10", "content": "<p>hi &amp; bye</p>", "created_at": "t", "account": {"id": "3"}, "replies_count": 1,
          "reblogs_count": 2, "favourites_count": 3, "url": "https://m.test/@a/10"}


def test_create_account_stores_user_token_and_approves():
    calls = []

    def h(req):
        calls.append((req.method, req.url.path, req.headers["authorization"]))
        if req.url.path == "/api/v1/accounts":
            return httpx.Response(200, json={"access_token": "UTOK"})
        if req.url.path.endswith("verify_credentials"):
            return httpx.Response(200, json={"id": "77"})
        return httpx.Response(200, json={})

    store = InMemoryTokenStore()
    assert make(h, store).create_account("ann", "a@x.org", "Ann") == "77"
    assert store.get("77") == "UTOK"
    assert ("POST", "/api/v1/admin/accounts/77/approve", "Bearer ADMIN") in calls
    assert ("PATCH", "/api/v1/accounts/update_credentials", "Bearer UTOK") in calls


def test_create_account_existing_lookup():
    def h(req):
        if req.method == "POST":
            return httpx.Response(422, json={"error": "taken"})
        return httpx.Response(200, json={"id": "5"})

    assert make(h).create_account("ann", "a@x.org", "Ann") == "5"


def test_user_actions_and_timelines():
    seen = {}

    def h(req):
        seen[(req.method, req.url.path)] = req.headers["authorization"]
        if req.url.path == "/api/v1/statuses" and req.method == "POST":
            return httpx.Response(200, json={"id": "10"})
        if "timelines" in req.url.path:
            return httpx.Response(200, json=[STATUS])
        if req.url.path.endswith("/following"):
            return httpx.Response(200, json=[{"id": "8"}])
        if req.url.path == "/api/v1/statuses/10":
            return httpx.Response(200, json=STATUS)
        if req.url.path == "/api/v1/statuses/404":
            return httpx.Response(404, json={"error": "no"})
        return httpx.Response(200, json={})

    store = InMemoryTokenStore()
    store.set("3", "UTOK")
    b = make(h, store)
    assert b.post_status("3", "hello", "unlisted", in_reply_to="9") == "10"
    b.follow("3", "8"); b.unfollow("3", "8"); b.block("3", "8")
    assert b.following("3") == ["8"]
    tl = b.home_timeline("3")
    assert tl[0]["text"] == "hi & bye" and tl[0]["account_id"] == "3" and tl[0]["favourites"] == 3
    assert b.public_timeline()[0]["id"] == "10"
    assert b.get_status("10")["url"].endswith("/10")
    assert b.get_status("404") is None
    assert seen[("POST", "/api/v1/statuses")] == "Bearer UTOK"


def test_suspend_delete_and_missing_token():
    calls = []

    def h(req):
        calls.append((req.method, req.url.path))
        return httpx.Response(200, json={})

    store = InMemoryTokenStore()
    store.set("3", "T")
    b = make(h, store)
    b.delete_account("3")
    assert calls == [("POST", "/api/v1/admin/accounts/3/action"), ("DELETE", "/api/v1/admin/accounts/3")]
    assert store.get("3") is None
    with pytest.raises(BridgeError):
        b.post_status("3", "x")


def test_html_to_text():
    assert html_to_text("<p>a</p><p>b<br>c</p>") == "a\nb\nc"


def test_db_token_store(db):
    s = DbTokenStore()
    s.set("a", "1")
    s.set("a", "2")
    assert s.get("a") == "2"
    s.delete("a")
    assert s.get("a") is None
