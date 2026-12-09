"""Third-pass audit N14 (Medium): groups did not remember removals, and blocks were ignored inside groups.

PoCs from /mnt/project-files/agora-audit/third-pass/poc/C/test_poc_c.py, turned into regressions. Decided behaviour
(docs/ASSUMPTIONS.md):
- a member removed by an admin can come back only through an admin: an admin's invite, or an admin approving their
  join request. Plain members' invites are refused. Leaving on your own is not a removal.
- someone a current member blocked cannot be invited, cannot ask to join (same 404 as a hidden group), and an admin
  cannot approve them. A block the joiner made does not keep them out.
- members who blocked each other (either way) do not see each other in the member list; the chat engine mutes the
  blocked person for the blocker (moderation block), and DMs, connect requests and secure messages are refused.
- after a declined join request, the same person can ask again only after 7 days.
"""
from datetime import timedelta

from agora.core import groups as core
from agora.modules.groups.models import GroupJoinRequest
from tests.conftest import auth


def connect(client, a, b):
    r = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a))
    assert r.status_code == 201, r.text
    assert client.post(f"/v1/requests/{r.json()['id']}/accept", headers=auth(b)).status_code == 200


def test_poc_kicked_member_cannot_be_readded_by_a_plain_member(client, db, make_user):
    admin, mem, kicked = make_user(), make_user(), make_user()
    connect(client, admin, mem)
    connect(client, mem, kicked)
    connect(client, admin, kicked)
    g = client.post("/v1/groups", json={"name": "G", "member_ids": [mem.id, kicked.id]}, headers=auth(admin)).json()
    assert client.delete(f"/v1/groups/{g['id']}/members/{kicked.id}", headers=auth(admin)).status_code == 200
    inv = client.post(f"/v1/groups/{g['id']}/invites", json={"user_id": kicked.id}, headers=auth(mem))
    assert inv.status_code == 403, inv.text  # before the fix: 201 and the kicked member was back at once
    # an admin can bring them back; accepting lifts the removal
    inv = client.post(f"/v1/groups/{g['id']}/invites", json={"user_id": kicked.id}, headers=auth(admin))
    assert inv.status_code == 201
    assert client.post(f"/v1/groups/invites/{inv.json()['id']}/accept", headers=auth(kicked)).status_code == 200
    ids = [x["user_id"] for x in client.get(f"/v1/groups/{g['id']}/members", headers=auth(admin)).json()]
    assert kicked.id in ids


def test_removed_member_join_request_needs_admin_and_leaving_is_not_removal(client, db, make_user):
    admin, kicked, leaver = make_user(), make_user(), make_user()
    connect(client, admin, kicked)
    connect(client, admin, leaver)
    g = client.post("/v1/groups", json={"name": "G", "member_ids": [kicked.id, leaver.id]}, headers=auth(admin)).json()
    client.delete(f"/v1/groups/{g['id']}/members/{kicked.id}", headers=auth(admin))
    client.post(f"/v1/groups/{g['id']}/leave", headers=auth(leaver))
    jr = client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(kicked))
    assert jr.status_code == 201
    assert client.post(f"/v1/groups/{g['id']}/join-requests/{jr.json()['id']}/approve", headers=auth(admin)).status_code == 200
    # the leaver can be re-invited by anyone connected (no removal recorded)
    from agora.modules.groups import api as gapi

    assert not gapi.is_removed(db, g["id"], leaver.id) and not gapi.is_removed(db, g["id"], kicked.id)


def test_poc_blocked_user_cannot_join_group_of_blocker(client, db, make_user):
    victim, admin, harasser = make_user(), make_user(), make_user()
    connect(client, admin, victim)
    g = client.post("/v1/groups", json={"name": "G", "member_ids": [victim.id]}, headers=auth(admin)).json()
    jr = client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(harasser)).json()
    assert client.post(f"/v1/moderation/blocks/{harasser.id}", headers=auth(victim)).status_code == 201
    r = client.post(f"/v1/groups/{g['id']}/join-requests/{jr['id']}/approve", headers=auth(admin))
    assert r.status_code == 403, r.text  # before the fix: 200 and the harasser shared the victim's channel
    assert not core.is_member(db, g["id"], harasser.id)
    # a new request is answered like a hidden group
    assert client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(harasser)).status_code == 404
    # nor can a member who is connected to the harasser invite them
    connect(client, admin, harasser)
    assert client.post(f"/v1/groups/{g['id']}/invites", json={"user_id": harasser.id}, headers=auth(admin)).status_code == 403


def test_members_who_blocked_each_other_do_not_see_each_other(client, db, make_user):
    admin, a, b = make_user(), make_user(), make_user()
    connect(client, admin, a)
    connect(client, admin, b)
    g = client.post("/v1/groups", json={"name": "G", "member_ids": [a.id, b.id]}, headers=auth(admin)).json()
    client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    seen_by_a = [x["user_id"] for x in client.get(f"/v1/groups/{g['id']}/members", headers=auth(a)).json()]
    seen_by_b = [x["user_id"] for x in client.get(f"/v1/groups/{g['id']}/members", headers=auth(b)).json()]
    seen_by_admin = [x["user_id"] for x in client.get(f"/v1/groups/{g['id']}/members", headers=auth(admin)).json()]
    assert b.id not in seen_by_a and a.id not in seen_by_b and {a.id, b.id} <= set(seen_by_admin)


def test_declined_join_request_cooldown(client, db, make_user):
    admin, u = make_user(), make_user()
    g = client.post("/v1/groups", json={"name": "G"}, headers=auth(admin)).json()
    jr = client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(u)).json()
    assert client.post(f"/v1/groups/{g['id']}/join-requests/{jr['id']}/decline", headers=auth(admin)).status_code == 200
    assert client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(u)).status_code == 409
    row = db.get(GroupJoinRequest, jr["id"])
    row.created_at = row.created_at - timedelta(days=8)
    db.commit()
    assert client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(u)).status_code == 201
