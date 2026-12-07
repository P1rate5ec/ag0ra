"""Cross-tenant regression: an external agent reaches a group only through its own active grant."""
from __future__ import annotations

import sys
import types

from agora.core import groups as core_groups
from agora.modules.byoagent import api
from agora.modules.byoagent.models import AgentGroupGrant
from tests.byoagent.test_byoagent import call, grant, mk, rpc
from tests.conftest import auth

SC = ["groups.read", "groups.post", "drafts.write"]


def _setup(client, db, make_user):
    o, other = make_user(), make_user()
    ga = core_groups.create_group(db, "A", o.id, [other.id], ai_policy="post")
    gb = core_groups.create_group(db, "B", o.id, [other.id], ai_policy="post")
    db.commit()
    a, t = mk(client, o, SC)
    return o, other, ga, gb, a, t["token"]


def _reads(client, tok, gid) -> bool:
    return not call(client, tok, "read_group_messages", {"group_id": gid})["isError"]


def _posts(client, tok, gid) -> bool:
    return not call(client, tok, "post_group_message", {"group_id": gid, "text": "hi"})["isError"]


def test_no_grant_no_reach_even_with_token_scopes(client, make_user, db, chat):
    _o, _, ga, _, a, tok = _setup(client, db, make_user)
    assert call(client, tok, "list_my_groups")["structuredContent"]["groups"] == []
    assert not _reads(client, tok, ga.id) and not _posts(client, tok, ga.id)
    assert call(client, tok, "draft_group_post", {"group_id": ga.id, "text": "x"})["isError"]
    assert chat.get_messages(ga.zulip_channel_id) == []
    assert not api.agent_has_group_grant(db, a["id"], ga.id, "read")


def test_grant_for_a_does_not_reach_b_and_scopes_apply(client, make_user, db, chat):
    o, _, ga, gb, a, tok = _setup(client, db, make_user)
    assert grant(client, o, a["id"], ga.id, ["read"]).status_code == 201
    assert _reads(client, tok, ga.id) and not _posts(client, tok, ga.id)  # read grant cannot post
    assert not _reads(client, tok, gb.id) and not _posts(client, tok, gb.id)
    assert [g["group_id"] for g in call(client, tok, "list_my_groups")["structuredContent"]["groups"]] == [ga.id]
    assert api.agent_has_group_grant(db, a["id"], ga.id, "read") and not api.agent_has_group_grant(db, a["id"], gb.id, "read")
    assert api.agent_has_group_grant(db, a["user_id"], ga.id, "read")  # the agent's users.id works too
    assert not api.agent_has_group_grant(db, a["id"], ga.id, "post")
    # a second agent of the same owner does not share the first agent's grant
    _a2, t2 = mk(client, o, SC, name="Other")
    assert not _reads(client, t2["token"], ga.id)


def test_revoked_grant_stops_access_immediately(client, make_user, db, chat):
    o, _, ga, _, a, tok = _setup(client, db, make_user)
    gid = grant(client, o, a["id"], ga.id).json()["id"]
    assert _reads(client, tok, ga.id) and _posts(client, tok, ga.id)
    assert client.delete(f"/v1/byoagent/group-grants/{gid}", headers=auth(o)).status_code == 200
    assert not _reads(client, tok, ga.id) and not _posts(client, tok, ga.id)
    assert client.get(f"/v1/byoagent/agents/{a['id']}/group-grants", headers=auth(o)).json() == []


def test_owner_leaving_group_stops_access(client, make_user, db, chat):
    o, _, ga, _, a, tok = _setup(client, db, make_user)
    grant(client, o, a["id"], ga.id)
    assert _reads(client, tok, ga.id)
    core_groups.remove_member(db, ga.id, o.id)
    db.commit()
    assert not _reads(client, tok, ga.id) and not _posts(client, tok, ga.id)
    # rejoining does not silently restore the grant
    core_groups.add_member(db, ga.id, o.id)
    db.commit()
    assert not _reads(client, tok, ga.id)
    assert db.query(AgentGroupGrant).filter(AgentGroupGrant.revoked_at.is_(None)).count() == 0


def test_policy_change_is_rechecked(client, make_user, db, chat):
    o, _, ga, _, a, tok = _setup(client, db, make_user)
    grant(client, o, a["id"], ga.id)
    ga.ai_policy = "read"
    db.commit()
    assert _reads(client, tok, ga.id) and not _posts(client, tok, ga.id)
    ga.ai_policy = "humans_only"
    db.commit()
    assert not _reads(client, tok, ga.id)
    assert call(client, tok, "draft_group_post", {"group_id": ga.id, "text": "x"})["isError"]
    assert call(client, tok, "list_my_groups")["structuredContent"]["groups"] == []


def test_admin_lists_and_revokes_non_admin_cannot(client, make_user, db, chat):
    owner, admin, member = make_user(), make_user(), make_user()
    g = core_groups.create_group(db, "G", admin.id, [owner.id, member.id], ai_policy="post")
    db.commit()
    a, t = mk(client, owner, SC)
    gid = grant(client, owner, a["id"], g.id).json()["id"]
    assert client.get(f"/v1/byoagent/groups/{g.id}/agent-grants", headers=auth(member)).status_code == 403
    assert client.delete(f"/v1/byoagent/groups/{g.id}/agent-grants/{gid}", headers=auth(member)).status_code == 403
    assert client.delete(f"/v1/byoagent/group-grants/{gid}", headers=auth(member)).status_code == 404  # not their grant
    listed = client.get(f"/v1/byoagent/groups/{g.id}/agent-grants", headers=auth(admin)).json()
    assert [x["id"] for x in listed] == [gid] and listed[0]["is_ai"]
    assert _reads(client, t["token"], g.id)
    r = client.delete(f"/v1/byoagent/groups/{g.id}/agent-grants/{gid}", headers=auth(admin))
    assert r.status_code == 200 and r.json()["revoked_by"] == admin.id
    assert not _reads(client, t["token"], g.id)
    # an admin of another group cannot revoke via their own group id
    other_g = core_groups.create_group(db, "H", member.id, ai_policy="post")
    db.commit()
    gid2 = grant(client, owner, a["id"], g.id).json()["id"]
    assert client.delete(f"/v1/byoagent/groups/{other_g.id}/agent-grants/{gid2}", headers=auth(member)).status_code == 404


def test_agent_principal_cannot_create_grants(client, make_user, db):
    _o, _, ga, _, a, tok = _setup(client, db, make_user)
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post(f"/v1/byoagent/agents/{a['id']}/group-grants", json={"group_id": ga.id}, headers=h).status_code == 401
    # the agent's own users row (is_agent=True) signed in by any other means is refused by require_human
    r = client.post(f"/v1/byoagent/agents/{a['id']}/group-grants", json={"group_id": ga.id}, headers=auth(a["user_id"]))
    assert r.status_code == 403
    # someone else's agent cannot be granted by a non-owner
    stranger = make_user()
    core_groups.add_member(db, ga.id, stranger.id)
    db.commit()
    assert client.post(f"/v1/byoagent/agents/{a['id']}/group-grants", json={"group_id": ga.id}, headers=auth(stranger)).status_code == 404
    assert db.query(AgentGroupGrant).count() == 0


def test_revoked_agent_grant_dead(client, make_user, db, chat):
    o, _, ga, _, a, _tok = _setup(client, db, make_user)
    grant(client, o, a["id"], ga.id)
    client.delete(f"/v1/byoagent/agents/{a['id']}", headers=auth(o))
    assert not api.agent_has_group_grant(db, a["id"], ga.id, "read")
    assert db.query(AgentGroupGrant).filter(AgentGroupGrant.revoked_at.is_(None)).count() == 0


def _tripwire(monkeypatch, on: set[str]) -> None:
    mod = types.ModuleType("agora.modules.tripwire.api")
    mod.switch_on = lambda db, name: name in on
    pkg = types.ModuleType("agora.modules.tripwire")
    pkg.api = mod
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", mod)


def test_kill_switches(client, make_user, db, chat, monkeypatch):
    o, _, ga, gb, a, tok = _setup(client, db, make_user)
    grant(client, o, a["id"], ga.id)
    _tripwire(monkeypatch, {"agent_grants"})
    r = grant(client, o, a["id"], gb.id)
    assert r.status_code == 503 and r.json()["detail"] == "paused by operator"
    assert _reads(client, tok, ga.id)  # existing grants keep working; only new ones are refused
    _tripwire(monkeypatch, {"agents"})
    r = rpc(client, tok, "tools/call", {"name": "whoami", "arguments": {}})
    assert r.status_code == 503 and r.json()["detail"] == "paused by operator"
    assert not api.agent_has_group_grant(db, a["id"], ga.id, "read")
    monkeypatch.undo()
    assert _reads(client, tok, ga.id)
