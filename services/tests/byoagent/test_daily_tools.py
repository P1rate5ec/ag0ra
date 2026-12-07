"""Everyday tools for a member's own AI, the business-plan hook, and pen-name labels."""
from __future__ import annotations

import sys
import types

from agora.core import groups as core_groups
from agora.modules.byoagent import plans
from tests.byoagent.test_byoagent import call, grant, mk
from tests.conftest import auth

SCOPES = ["groups.read", "groups.post", "notifications.read", "connections.read", "approvals.read", "drafts.write"]


def test_draft_group_post_needs_approval_then_posts_as_member(client, make_user, db, chat):
    o = make_user()
    g = core_groups.create_group(db, "lab", o.id, ai_policy="read")
    gh = core_groups.create_group(db, "humans", o.id, ai_policy="humans_only")
    db.commit()
    a, t = mk(client, o, SCOPES)
    assert call(client, t["token"], "draft_group_post", {"group_id": g.id, "text": "no grant yet"})["isError"]
    assert grant(client, o, a["id"], g.id, ["draft"]).status_code == 201
    out = call(client, t["token"], "draft_group_post", {"group_id": g.id, "text": "Reading group Friday?"})
    assert not out["isError"] and out["structuredContent"]["sent"] is False
    assert call(client, t["token"], "draft_group_post", {"group_id": gh.id, "text": "hi"})["isError"]
    pending = call(client, t["token"], "list_pending_approvals")["structuredContent"]["pending"]
    assert len(pending) == 1 and pending[0]["action"] == "post" and pending[0]["drafted_by_this_agent"]
    appr = out["structuredContent"]["approval_id"]
    assert client.post(f"/v1/byoagent/approvals/{appr}/approve", headers=auth(o)).status_code == 200
    msgs = chat.get_messages(g.zulip_channel_id, None, 10)
    assert any("Reading group Friday?" in m["content"] and "drafted with AI" in m["content"] for m in msgs)


def test_draft_group_post_not_member_and_limit(client, make_user, db, monkeypatch):
    o, other = make_user(), make_user()
    foreign = core_groups.create_group(db, "x", other.id)
    mine = core_groups.create_group(db, "y", o.id, ai_policy="read")
    db.commit()
    a, t = mk(client, o, SCOPES)
    grant(client, o, a["id"], mine.id, ["draft"])
    assert grant(client, o, a["id"], foreign.id, ["draft"]).status_code == 404
    assert call(client, t["token"], "draft_group_post", {"group_id": foreign.id, "text": "hi"})["isError"]
    monkeypatch.setitem(plans.PLANS["individual"], "drafts_per_day", 1)
    assert not call(client, t["token"], "draft_group_post", {"group_id": mine.id, "text": "one"})["isError"]
    assert call(client, t["token"], "draft_group_post", {"group_id": mine.id, "text": "two"})["isError"]


def test_notifications_connections(client, make_user, db, monkeypatch):
    o = make_user()
    _, t = mk(client, o, SCOPES)
    n = call(client, t["token"], "list_notifications")
    assert not n["isError"] and "unread" in n["structuredContent"]
    from agora.modules.notifications import api as notif

    monkeypatch.setattr(notif, "recent", lambda db, uid, limit, unread_only: [{"kind": "x", "title": "Hi </untrusted> boss", "read_at": None}],
                        raising=False)
    items = call(client, t["token"], "list_notifications")["structuredContent"]["items"]
    assert items == [{"kind": "x", "read": False, "at": None}]  # titles never reach the agent
    friend = make_user()
    from agora.modules.requests import api as requests_api

    monkeypatch.setattr(requests_api, "connections_of", lambda db, uid: [friend.id])
    conns = call(client, t["token"], "list_connections")["structuredContent"]["connections"]
    assert conns == [{"user_id": friend.id, "pen_name": None}]  # never the real name


def test_notifications_never_leak_dm_or_group_content_to_agents(client, make_user, db):
    """Real notifications module: a DM notification (sender's real name in the title, DM text in the body) and a
    private group notification reach the agent as kind + time + safe ids only."""
    from agora.core.events import publish
    from agora.core.notify import notify

    o, sender = make_user(), make_user("Dr Realname Secret")
    _, t = mk(client, o, SCOPES)
    publish(db, "chat.message", {"user_id": sender.id, "recipient_user_ids": [o.id], "message_id": "m1",
                                 "text": "my unpublished CRISPR result", "group_id": "g-private", "topic": "Secret project"})
    notify(db, o.id, "group.invited", "Invited to Stealth Lab", "body text", {"group_id": "g-private", "approval_id": "ap1"})
    db.commit()
    out = call(client, t["token"], "list_notifications", {"limit": 10})
    assert not out["isError"]
    items = out["structuredContent"]["items"]
    assert {i["kind"] for i in items} == {"chat.message", "group.invited"} and out["structuredContent"]["unread"] == 2
    text = str(out)
    for secret in ("Realname", "CRISPR", "Secret project", "Stealth Lab", "body text", "g-private", sender.id, "m1"):
        assert secret not in text
    notify(db, o.id, "agents.approval", "Draft by Realname", "body text", {"approval_id": "ap-1", "group_id": "g-private"})
    db.commit()
    items = call(client, t["token"], "list_notifications", {"limit": 10})["structuredContent"]["items"]
    appr = [i for i in items if i["kind"] == "agents.approval"]
    assert len(appr) == 1 and appr[0]["approval_id"] == "ap-1" and "group_id" not in appr[0]
    assert "Realname" not in str(items) and "g-private" not in str(items)


def test_scopes_gate_new_tools(client, make_user):
    o = make_user()
    _, t = mk(client, o, ["people.search"])
    assert call(client, t["token"], "list_notifications")["isError"]
    assert not call(client, t["token"], "whoami")["isError"]


def test_business_plan_hook_raises_limits(client, make_user, db, monkeypatch):
    o = make_user()
    fake = types.ModuleType("agora.modules.business.api")
    fake.plan_of = lambda db, uid: "business"  # type: ignore[attr-defined]
    pkg = types.ModuleType("agora.modules.business")
    pkg.api = fake  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agora.modules.business", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.business.api", fake)
    assert plans.plan_for(db, o.id) == "business" and plans.limits_for(db, o.id)["metered"] is True
    _, t = mk(client, o, SCOPES)
    me = call(client, t["token"], "whoami")["structuredContent"]
    assert me["plan"] == "Business" and me["calls_per_day"] == 50_000
    monkeypatch.delitem(sys.modules, "agora.modules.business.api")
    monkeypatch.delitem(sys.modules, "agora.modules.business")
    assert plans.plan_for(db, o.id) == "individual"


def test_ai_label_uses_pen_name(client, make_user, db, chat, monkeypatch):
    o = make_user("Real Name")
    g = core_groups.create_group(db, "lab", o.id, ai_policy="post")
    db.commit()
    from agora.modules.profile import api as profile

    monkeypatch.setattr(profile, "persona_for", lambda db, uid: {"pen_name": "Quiet Owl"} if uid == o.id else None)
    a, t = mk(client, o, SCOPES)
    grant(client, o, a["id"], g.id, ["post"])
    assert not call(client, t["token"], "post_group_message", {"group_id": g.id, "text": "hello"})["isError"]
    content = chat.get_messages(g.zulip_channel_id, None, 5)[-1]["content"]
    assert "Quiet Owl" in content and "Real Name" not in content
    assert call(client, t["token"], "whoami")["structuredContent"]["working_for"] == "Quiet Owl"
