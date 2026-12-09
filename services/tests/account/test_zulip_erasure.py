"""Audit H4, chat side: a new member is never linked to a deleted member's deactivated chat account, and the chat
scrub renames, moves the email to a tombstone, optionally deletes messages, and deactivates. MockTransport only:
the Zulip endpoints used here (PATCH /users/{id} email, sender narrow) are not verified against a live server."""
from __future__ import annotations

from urllib.parse import parse_qs

import httpx

from agora.modules.bridge.zulip_client import ZulipBridge


def make(handler):
    return ZulipBridge("https://z.test", "bot@z.test", "key", transport=httpx.MockTransport(handler))


def form(req):
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


def ok(**kw):
    return httpx.Response(200, json={"result": "success", **kw})


def err(msg="Email already in use"):
    return httpx.Response(400, json={"result": "error", "msg": msg})


def test_active_existing_user_is_still_reused():
    def h(req):
        if req.method == "POST":
            return err()
        return ok(user={"user_id": 7, "is_active": True})

    assert make(h).create_user("a@x.org", "Ann") == "7"


def test_deactivated_user_is_retired_and_a_fresh_one_created():
    log, posts = [], []

    def h(req):
        log.append((req.method, req.url.path, form(req) if req.content else {}))
        if req.method == "POST":
            posts.append(form(req)["email"])
            return err() if len(posts) == 1 else ok(user_id=99)
        if req.method == "GET":
            return ok(user={"user_id": 7, "is_active": False})
        return ok()  # PATCH email accepted

    assert make(h).create_user("a@x.org", "Ann") == "99"
    patch = next(e for e in log if e[0] == "PATCH")
    assert patch[1] == "/api/v1/users/7" and patch[2]["email"].endswith("@users.agora.invalid")
    assert posts == ["a@x.org", "a@x.org"]


def test_deactivated_user_and_email_change_refused_uses_a_plus_address():
    posts = []

    def h(req):
        if req.method == "POST":
            posts.append(form(req)["email"])
            return err() if posts[-1] == "a@x.org" else ok(user_id=100)
        if req.method == "GET":
            return ok(user={"user_id": 7, "is_active": False})
        return err("Insufficient permission")

    assert make(h).create_user("a@x.org", "Ann") == "100"
    assert posts[-1].startswith("a+agora-") and posts[-1].endswith("@x.org")


def test_scrub_user_renames_tombstones_deletes_and_deactivates():
    log = []
    msgs = [[{"id": 1}, {"id": 2}], []]

    def h(req):
        log.append((req.method, req.url.path))
        if req.method == "GET" and req.url.path.endswith("/messages"):
            return ok(messages=msgs.pop(0))
        return ok()

    out = make(h).scrub_user("5", tombstone="deleted-5@users.agora.invalid", delete_messages=True)
    assert out == {"renamed": True, "email_changed": True, "messages_deleted": 2}
    assert ("DELETE", "/api/v1/messages/1") in log and ("DELETE", "/api/v1/messages/2") in log
    assert log[-1] == ("DELETE", "/api/v1/users/5")


def test_scrub_stops_when_messages_cannot_be_deleted():
    def h(req):
        if req.method == "GET":
            return ok(messages=[{"id": 1}])
        if req.method == "DELETE" and "/messages/" in req.url.path:
            return err("not allowed")
        return ok()

    assert make(h).scrub_user("5", delete_messages=True)["messages_deleted"] == 0
