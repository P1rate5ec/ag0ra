"""Third-pass N1/N8: the feed bridge's admin lookups (unlinked accounts by exact e-mail, local account listing with
Link pagination) and the follower calls. MockTransport only: the endpoints are UNVERIFIED against a live engine."""
from __future__ import annotations

import httpx

from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore


def _acct(i: str, email: str, **kw):
    return {"id": i, "username": f"u{i}", "email": email, "suspended": False, "role": {"id": "-99"}, **kw}


def test_find_accounts_keeps_exact_email_matches_only():
    seen = []

    def h(req):
        seen.append((req.url.path, dict(req.url.params), req.headers["authorization"]))
        return httpx.Response(200, json=[_acct("1", "ann@x.org"), _acct("2", "ann@x.org.evil"), _acct("3", "ANN@x.org")])

    b = MastodonBridge("https://m.test", "ADMIN", InMemoryTokenStore(), transport=httpx.MockTransport(h))
    assert [a["id"] for a in b.find_accounts(email="Ann@X.org")] == ["1", "3"]
    assert seen[0][0] == "/api/v2/admin/accounts" and seen[0][1]["email"] == "Ann@X.org"
    assert seen[0][1]["origin"] == "local" and seen[0][2] == "Bearer ADMIN"
    assert b.find_accounts() == []


def test_listing_follows_link_pages_but_never_leaves_the_internal_host():
    hosts = []

    def h(req):
        hosts.append((req.url.host, req.url.path, req.url.params.get("max_id")))
        if req.url.params.get("max_id") == "5":
            return httpx.Response(200, json=[_acct("4", "d@x.org")])
        # The engine names its public host (or anything) in Link; only path + query are used, against base_url.
        return httpx.Response(200, json=[_acct("6", "f@x.org", suspended=False)],
                              headers={"Link": '<https://evil.example/api/v2/admin/accounts?max_id=5>; rel="next"'})

    b = MastodonBridge("http://mastodon-web:3000", "ADMIN", InMemoryTokenStore(), transport=httpx.MockTransport(h))
    assert [a["id"] for a in b.list_accounts()] == ["6", "4"]
    assert {host for host, _, _ in hosts} == {"mastodon-web"}


def test_followers_and_remove_use_the_members_token():
    calls = []

    def h(req):
        calls.append((req.method, req.url.path, req.headers["authorization"]))
        if req.method == "GET":
            return httpx.Response(200, json=[{"id": "8"}, {"id": "9"}])
        return httpx.Response(200, json={})

    store = InMemoryTokenStore()
    store.set("7", "KIDTOK")
    b = MastodonBridge("https://m.test", "ADMIN", store, transport=httpx.MockTransport(h))
    assert b.followers("7") == ["8", "9"]
    b.remove_from_followers("7", "8")
    assert calls[-1] == ("POST", "/api/v1/accounts/8/remove_from_followers", "Bearer KIDTOK")
