"""Membership states (invited, pending, member, removed, banned), provenance, bans (third-pass N14) and the public
group directory (plan Phase 2 item 6)."""
from __future__ import annotations

import pytest

from agora.core import groups as core
from agora.modules.groups import api as groups_api
from agora.modules.groups import service
from agora.modules.moderation import service as mod_service
from tests.conftest import auth


@pytest.fixture
def connected(monkeypatch):
    pairs: set[frozenset] = set()
    monkeypatch.setattr(service, "are_connected", lambda db, a, b: frozenset((a, b)) in pairs)
    return pairs


def _states(client, user):
    return {r["group_name"]: r["state"] for r in client.get("/v1/groups/memberships/mine", headers=auth(user)).json()}


def test_states_walk_through_invite_request_member_removed_banned(client, db, make_user, connected):
    admin, ann, bo = make_user("Admin"), make_user("Ann"), make_user("Bo")
    connected.add(frozenset((admin.id, ann.id)))
    gid = client.post("/v1/groups", json={"name": "Lab", "visibility": "public"}, headers=auth(admin)).json()["id"]
    assert _states(client, ann) == {}
    inv = client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(admin)).json()["id"]
    assert _states(client, ann) == {"Lab": "invited"}
    rid = client.post(f"/v1/groups/{gid}/join-requests", json={}, headers=auth(bo)).json()["id"]
    assert _states(client, bo) == {"Lab": "pending"}
    client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(ann))
    assert _states(client, ann) == {"Lab": "member"}
    assert client.get(f"/v1/groups/{gid}", headers=auth(ann)).json()["my_state"] == "member"
    assert groups_api.membership_provenance(db, gid, ann.id) == {"via": "invite", "by_user_id": admin.id,
                                                                 "link": False, "vetted": True}
    client.post(f"/v1/groups/{gid}/join-requests/{rid}/approve", headers=auth(admin))
    assert groups_api.membership_provenance(db, gid, bo.id)["via"] == "request"
    assert groups_api.membership_provenance(db, gid, admin.id)["via"] == "created"
    assert client.delete(f"/v1/groups/{gid}/members/{ann.id}", headers=auth(admin)).status_code == 200
    assert _states(client, ann) == {"Lab": "removed"}
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": bo.id}, headers=auth(admin)).status_code == 201
    assert not core.is_member(db, gid, bo.id)
    assert _states(client, bo) == {"Lab": "banned"}
    bans = client.get(f"/v1/groups/{gid}/bans", headers=auth(admin)).json()
    assert [b["user_id"] for b in bans] == [bo.id] and bans[0]["banned_by"] == admin.id
    assert client.delete(f"/v1/groups/{gid}/bans/{bo.id}", headers=auth(admin)).json()["state"] == "removed"
    assert _states(client, bo) == {"Lab": "removed"}


def test_removed_member_only_reinvited_by_an_admin(client, db, make_user, connected):
    """N14: a removed member cannot be pulled straight back in by an ordinary member."""
    admin, mem, ann = make_user(), make_user(), make_user()
    connected.update({frozenset((admin.id, mem.id)), frozenset((admin.id, ann.id)), frozenset((mem.id, ann.id))})
    gid = client.post("/v1/groups", json={"name": "x", "member_ids": [mem.id, ann.id]}, headers=auth(admin)).json()["id"]
    client.delete(f"/v1/groups/{gid}/members/{ann.id}", headers=auth(admin))
    r = client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(mem))
    assert r.status_code == 403 and "removed" in r.json()["detail"]
    assert client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(admin)).status_code == 201


def test_banned_person_cannot_be_invited_request_or_accept(client, db, make_user, connected):
    admin, ann = make_user(), make_user()
    connected.add(frozenset((admin.id, ann.id)))
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(admin)).json()["id"]
    inv = client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(admin)).json()["id"]
    client.post(f"/v1/groups/{gid}/bans", json={"user_id": ann.id}, headers=auth(admin))
    assert client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(ann)).status_code == 409  # revoked by the ban
    assert client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(admin)).status_code == 403
    assert client.post(f"/v1/groups/{gid}/join-requests", json={}, headers=auth(ann)).status_code == 404
    # leaving or being removed again never lifts a ban
    from agora.modules.groups import states

    states.record_exit(db, gid, ann.id, "left")
    assert states.is_banned(db, gid, ann.id)


def test_ban_rules(client, make_user, connected):
    admin, co, mem = make_user(), make_user(), make_user()
    connected.update({frozenset((admin.id, co.id)), frozenset((admin.id, mem.id))})
    gid = client.post("/v1/groups", json={"name": "x", "member_ids": [co.id, mem.id]}, headers=auth(admin)).json()["id"]
    client.put(f"/v1/groups/{gid}/members/{co.id}/role", json={"role": "admin"}, headers=auth(admin))
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": admin.id}, headers=auth(admin)).status_code == 400
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": co.id}, headers=auth(admin)).status_code == 409
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": admin.id}, headers=auth(mem)).status_code == 403
    assert client.get(f"/v1/groups/{gid}/bans", headers=auth(mem)).status_code == 403


def test_join_request_list_flags_previously_removed(client, make_user, connected):
    admin, ann = make_user(), make_user()
    connected.add(frozenset((admin.id, ann.id)))
    gid = client.post("/v1/groups", json={"name": "x", "member_ids": [ann.id]}, headers=auth(admin)).json()["id"]
    client.delete(f"/v1/groups/{gid}/members/{ann.id}", headers=auth(admin))
    client.post(f"/v1/groups/{gid}/join-requests", json={}, headers=auth(ann))
    reqs = client.get(f"/v1/groups/{gid}/join-requests", headers=auth(admin)).json()
    assert reqs[0]["was_removed"] is True


# ---------------------------------------------------------------- discovery
def test_explore_lists_public_groups_only(client, db, make_user):
    a, b, viewer = make_user(), make_user(), make_user()
    pub = client.post("/v1/groups", json={"name": "Open Soil", "description": "public soil talk", "visibility": "public"},
                      headers=auth(a)).json()["id"]
    client.post("/v1/groups", json={"name": "Secret Soil", "description": "private"}, headers=auth(a))
    blocked = client.post("/v1/groups", json={"name": "Blocked Soil", "visibility": "public"}, headers=auth(b)).json()["id"]
    mod_service.block(db, viewer.id, b.id)
    db.commit()
    body = client.get("/v1/groups/explore", params={"q": "soil"}, headers=auth(viewer)).json()
    assert [g["id"] for g in body["groups"]] == [pub] and body["total"] == 1
    card = body["groups"][0]
    assert set(card) == {"id", "name", "description", "kind", "member_count", "visibility", "my_state"}
    assert card["my_state"] == "none" and card["member_count"] == 1
    assert blocked not in [g["id"] for g in client.get("/v1/groups/explore", headers=auth(viewer)).json()["groups"]]


def test_visibility_patch_and_unlistable_kinds(client, make_user):
    a, viewer = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "Later public"}, headers=auth(a)).json()["id"]
    assert client.get(f"/v1/groups/{gid}", headers=auth(a)).json()["visibility"] == "private"
    assert client.get("/v1/groups/explore", headers=auth(viewer)).json()["groups"] == []
    r = client.patch(f"/v1/groups/{gid}", json={"visibility": "public"}, headers=auth(a))
    assert r.status_code == 200 and r.json()["visibility"] == "public"
    assert [g["id"] for g in client.get("/v1/groups/explore", headers=auth(viewer)).json()["groups"]] == [gid]
    r = client.post("/v1/groups", json={"name": "i", "kind": "interview", "visibility": "public"}, headers=auth(a))
    assert r.status_code == 400
    assert client.patch(f"/v1/groups/{gid}", json={"visibility": "secret"}, headers=auth(a)).status_code == 422


def test_legacy_discoverable_flag_still_lists(db, client, make_user):
    a, viewer = make_user(), make_user()
    g = core.create_group(db, "Legacy", a.id, meta={"discoverable": True})
    db.commit()
    assert [x["id"] for x in client.get("/v1/groups/explore", headers=auth(viewer)).json()["groups"]] == [g.id]


def test_group_preview_by_id(client, make_user, connected):
    a, viewer, invited = make_user(), make_user(), make_user()
    connected.add(frozenset((a.id, invited.id)))
    pub = client.post("/v1/groups", json={"name": "P", "description": "d", "visibility": "public"}, headers=auth(a)).json()["id"]
    priv = client.post("/v1/groups", json={"name": "Q", "description": "secret d"}, headers=auth(a)).json()["id"]
    assert client.get(f"/v1/groups/{pub}/preview", headers=auth(viewer)).json()["description"] == "d"
    assert client.get(f"/v1/groups/{priv}/preview", headers=auth(viewer)).status_code == 404  # same as missing
    assert client.get("/v1/groups/nope/preview", headers=auth(viewer)).status_code == 404
    client.post(f"/v1/groups/{priv}/invites", json={"user_id": invited.id}, headers=auth(a))
    pv = client.get(f"/v1/groups/{priv}/preview", headers=auth(invited)).json()
    assert pv["my_state"] == "invited" and pv["description"] == "" and pv["name"] == "Q"


def test_explore_fails_closed_without_block_checks(client, make_user, monkeypatch):
    from agora.modules.moderation import api as mod_api

    viewer = make_user()

    def broken(db, uid):
        raise RuntimeError("down")

    monkeypatch.setattr(mod_api, "blocked_ids", broken)
    assert client.get("/v1/groups/explore", headers=auth(viewer)).status_code == 503


def test_account_deletion_erases_group_records_and_links(client, db, make_user, connected):
    """Found by tests/integration/test_mvp_loop.py: the new tables must not keep a deleted member's id."""
    from sqlalchemy import select

    from agora.modules.groups import handlers, links
    from agora.modules.groups.models import GroupInviteLink, GroupMemberRecord

    admin, ann = make_user(), make_user()
    connected.add(frozenset((admin.id, ann.id)))
    gid = client.post("/v1/groups", json={"name": "x", "member_ids": [ann.id]}, headers=auth(admin)).json()["id"]
    co = client.post(f"/v1/groups/{gid}/links", json={"max_uses": 5}, headers=auth(admin)).json()
    exported = groups_api.export_user_data(db, ann.id)
    assert exported["memberships"] == [{"group_id": gid, "group_name": "x", "state": "member"}]
    handlers.on_user_deleted(db, {"user_id": admin.id})
    db.commit()
    assert db.execute(select(GroupMemberRecord).where(GroupMemberRecord.user_id == admin.id)).first() is None
    assert db.execute(select(GroupMemberRecord).where(GroupMemberRecord.by_user_id == admin.id)).first() is None
    link = db.get(GroupInviteLink, co["id"])
    assert link.created_by == "" and links.link_status(link) == "revoked"
