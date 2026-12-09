"""Third-pass audit N2 (Critical): the "share a group" safeguard for 13-17 year olds could be manufactured four ways.

Each PoC from /mnt/project-files/agora-audit/third-pass/poc/ (C/test_poc_c.py, C/test_poc_c3.py, C/test_poc_c4.py,
F/test_f6_rooms.py) is turned around here: the same steps now leave the teen unreachable, and the legitimate paths
(connection, a group the teen chose, invites the teen accepts) still work.
"""
from datetime import timedelta

from agora.core import groups as core
from agora.modules.agents import personal
from agora.modules.agents import runtime as rt
from agora.modules.groups import api as gapi
from agora.modules.moderation import api as mod
from tests.conftest import auth
from tests.moderation.teen_helpers import chosen_group

KEY = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----"


def teen(make_user, name="Teen"):
    return make_user(name, age_checked=True, adult_confirmed=False)


def connect(client, a, b):
    r = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a))
    assert r.status_code == 201, r.text
    assert client.post(f"/v1/requests/{r.json()['id']}/accept", headers=auth(b)).status_code == 200


def ask(client, a, b):
    return client.post("/v1/requests", json={"to_user_id": b.id, "note": "hi"}, headers=auth(a))


# ---------------------------------------------------------------- (c) member invites / group creation
def test_poc_c_member_invite_no_longer_bridges_a_stranger_to_a_teen(client, db, make_user):
    m = teen(make_user)
    b, a = make_user("Bridge"), make_user("Stranger")
    assert ask(client, a, m).status_code == 403
    connect(client, m, b)
    connect(client, a, b)
    g = client.post("/v1/groups", json={"name": "Study", "member_ids": [m.id]}, headers=auth(b)).json()
    # the teen was invited, not added
    assert not core.is_member(db, g["id"], m.id)
    (inv,) = client.get("/v1/groups/invites/mine", headers=auth(m)).json()
    assert client.post(f"/v1/groups/invites/{inv['id']}/accept", headers=auth(m)).status_code == 200
    inv2 = client.post(f"/v1/groups/{g['id']}/invites", json={"user_id": a.id}, headers=auth(b)).json()
    assert client.post(f"/v1/groups/invites/{inv2['id']}/accept", headers=auth(a)).status_code == 200
    r = ask(client, a, m)
    assert r.status_code == 403, r.text  # before the fix: 201, the stranger reached the teen's inbox
    assert not mod.teen_pair_allowed(db, a.id, m.id)


def test_teen_chosen_group_counts_after_min_time_and_not_before(client, db, make_user):
    adult, kid = make_user("Adult"), teen(make_user)
    g = chosen_group(db, make_user, adult, kid, hours=1)
    assert ask(client, adult, kid).status_code == 403  # joined an hour ago: too soon
    m = core.membership(db, g.id, kid.id)
    m.joined_at = m.joined_at - timedelta(hours=80)
    core.membership(db, g.id, adult.id).joined_at = m.joined_at - timedelta(days=15)  # review safety #4: 14 days
    db.commit()
    assert ask(client, adult, kid).status_code == 201


def test_group_created_by_the_adult_never_counts(client, db, make_user):
    adult, kid = make_user("Adult"), teen(make_user)
    g = core.create_group(db, "Mine", adult.id, [])
    gapi.record_origin(db, g.id, adult.id, "created", adult.id, True)
    core.add_member(db, g.id, kid.id)
    gapi.record_origin(db, g.id, kid.id, "join_request", adult.id, True)
    core.membership(db, g.id, kid.id).joined_at -= timedelta(days=30)
    core.membership(db, g.id, adult.id).joined_at -= timedelta(days=31)
    db.commit()
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_adult_who_arrives_after_the_teen_does_not_count(client, db, make_user):
    adult, kid = make_user("Adult"), teen(make_user)
    g = chosen_group(db, make_user, make_user("Other"), kid, hours=100)
    core.add_member(db, g.id, adult.id)
    gapi.record_origin(db, g.id, adult.id, "join_request", g.created_by, True)
    db.commit()
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_teen_who_lets_an_adult_in_counts(client, db, make_user):
    adult, kid = make_user("Adult"), teen(make_user)
    g = client.post("/v1/groups", json={"name": "Teen club"}, headers=auth(kid)).json()
    jr = client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": ""}, headers=auth(adult)).json()
    assert client.post(f"/v1/groups/{g['id']}/join-requests/{jr['id']}/approve", headers=auth(kid)).status_code == 200
    assert ask(client, adult, kid).status_code == 201


# ---------------------------------------------------------------- (a) group interviews
def test_poc_a_group_interview_cannot_pull_in_a_teen(client, db, make_user):
    kid, adult = teen(make_user), make_user("Stranger")
    assert ask(client, adult, kid).status_code == 403
    g = client.post("/v1/groups", json={"name": "My group"}, headers=auth(adult)).json()
    r = client.post("/v1/requests/group-interviews", json={"group_id": g["id"], "newcomer_id": kid.id}, headers=auth(adult))
    assert r.status_code == 403, r.text  # before the fix: 201 and the teen sat in a private channel with the adult
    db.expire_all()
    assert "interview" not in [x.kind for x in core.groups_of(db, kid.id)]
    assert ask(client, adult, kid).status_code == 403


def test_interview_after_teen_asks_to_join_still_works_and_does_not_unlock_requests(client, db, make_user):
    kid, adult = teen(make_user), make_user("Admin")
    g = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(adult)).json()
    assert client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": "hi"}, headers=auth(kid)).status_code == 201
    r = client.post("/v1/requests/group-interviews", json={"group_id": g["id"], "newcomer_id": kid.id}, headers=auth(adult))
    assert r.status_code == 201, r.text
    db.expire_all()
    assert "interview" in [x.kind for x in core.groups_of(db, kid.id)]
    assert ask(client, adult, kid).status_code == 403  # interview channels never count


# ---------------------------------------------------------------- (b) AI study rooms
def test_poc_b_ai_room_refuses_blocked_or_unreachable_teen_owner(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # AI rooms / secure messages are off at launch
    adult, kid = make_user("Adult"), teen(make_user)
    for u in (adult, kid):
        rt.get_settings_row(db, u.id).ai_opt_in = True
    db.commit()
    a_agent, t_agent = personal.create_personal(db, adult.id), personal.create_personal(db, kid.id)
    db.commit()
    body = {"name": "hi", "question": "q", "agent_ids": [a_agent.id, t_agent.id]}
    r = client.post("/v1/agents/rooms", json=body, headers=auth(adult))
    assert r.status_code == 403, r.text  # stranger: no room with the teen's agent
    assert client.post(f"/v1/moderation/blocks/{adult.id}", headers=auth(kid)).status_code == 201
    connect_ok = mod.teen_pair_allowed(db, adult.id, kid.id)
    assert not connect_ok
    assert client.post("/v1/agents/rooms", json=body, headers=auth(adult)).status_code == 403
    db.expire_all()
    assert all(g.kind != "ai_room" for g in core.groups_of(db, kid.id))


def test_ai_room_between_connected_adults_invites_owner_instead_of_adding(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # AI rooms / secure messages are off at launch
    a, b = make_user("A"), make_user("B")
    connect(client, a, b)
    for u in (a, b):
        rt.get_settings_row(db, u.id).ai_opt_in = True
    db.commit()
    ag_a, ag_b = personal.create_personal(db, a.id), personal.create_personal(db, b.id)
    db.commit()
    r = client.post("/v1/agents/rooms", json={"name": "r", "question": "q", "agent_ids": [ag_a.id, ag_b.id]}, headers=auth(a))
    assert r.status_code == 200, r.text
    gid = r.json()["group_id"]
    db.expire_all()
    assert core.is_member(db, gid, ag_b.user_id) and not core.is_member(db, gid, b.id)
    (inv,) = [i for i in client.get("/v1/groups/invites/mine", headers=auth(b)).json() if i["group_id"] == gid]
    assert client.post(f"/v1/groups/invites/{inv['id']}/accept", headers=auth(b)).status_code == 200
    db.expire_all()
    assert core.is_member(db, gid, b.id)


# ---------------------------------------------------------------- (d) secure messages
def test_poc_d_discuss_group_no_longer_opens_secure_messages_to_a_teen(client, db, make_user, social, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # AI rooms / secure messages are off at launch
    kid, adult = teen(make_user), make_user("Stranger")
    sid = client.post("/v1/feed/posts", json={"text": "my science fair project"}, headers=auth(kid)).json()["status_id"]
    assert client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(kid)).status_code == 200
    client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(adult))  # self-join (may or may not be refused elsewhere)
    dev = client.post("/v1/securemsg/devices", json={"suite": "openpgp", "openpgp_key": KEY}, headers=auth(kid))
    assert dev.status_code == 200, dev.text
    b = client.post("/v1/securemsg/bundles/query", json={"user_ids": [kid.id]}, headers=auth(adult)).json()
    assert kid.id not in b["users"]
    r = client.post("/v1/securemsg/messages", json={"mode": "openpgp",
                    "header": {"v": 1, "suite": "openpgp", "conv": "conv12345", "msg": "m1"},
                    "ciphertext": "-----BEGIN PGP MESSAGE-----\nx\n-----END PGP MESSAGE-----",
                    "deliveries": [{"device_id": dev.json()["device_id"]}]}, headers=auth(adult))
    assert r.status_code != 200  # before the fix: 200, an end-to-end message Agora cannot moderate


def test_secure_messages_between_connected_teen_and_adult_still_work(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # AI rooms / secure messages are off at launch
    kid, adult = teen(make_user), make_user("Mentor")
    connect(client, kid, adult)
    assert client.post("/v1/securemsg/devices", json={"suite": "openpgp", "openpgp_key": KEY}, headers=auth(kid)).status_code == 200
    b = client.post("/v1/securemsg/bundles/query", json={"user_ids": [kid.id]}, headers=auth(adult)).json()
    assert kid.id in b["users"]


# ---------------------------------------------------------------- paper rooms
def test_paper_room_join_needs_may_reach_with_every_member(db, make_user):
    from agora.modules.paperrooms import service as pr

    host, kid, adult = make_user("Host"), teen(make_user), make_user("Stranger")
    g = core.create_group(db, "Paper: x", host.id, [kid.id], kind="paper_room")
    db.commit()
    assert not pr._may_join(db, g.id, adult.id)  # the stranger cannot reach the teen in the room
    g2 = core.create_group(db, "Paper: y", host.id, [], kind="paper_room")
    db.commit()
    assert pr._may_join(db, g2.id, adult.id)  # adults-only room: unchanged


def test_teen_newcomer_interview_leaves_out_adult_members_who_may_not_reach_them(client, db, make_user):
    """Review safety #6: only the admin's reach was checked, so every adult member of the group was added to a private
    channel (and the video link) with a teen newcomer."""
    from agora.modules.requests.models import Interview

    kid, admin, stranger, friend = teen(make_user), make_user("Admin"), make_user("Stranger"), make_user("Friend")
    connect(client, kid, friend)
    g = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(admin)).json()
    for m in (stranger, friend):
        core.add_member(db, g["id"], m.id)
    db.commit()
    assert client.post(f"/v1/groups/{g['id']}/join-requests", json={"note": "hi"}, headers=auth(kid)).status_code == 201
    r = client.post("/v1/requests/group-interviews", json={"group_id": g["id"], "newcomer_id": kid.id}, headers=auth(admin))
    assert r.status_code == 201, r.text
    db.expire_all()
    iv = db.query(Interview).filter_by(newcomer_id=kid.id).one()
    assert not core.is_member(db, iv.interview_group_id, stranger.id)  # before the fix: added
    assert stranger.id not in iv.participant_ids
    assert core.is_member(db, iv.interview_group_id, kid.id) and core.is_member(db, iv.interview_group_id, admin.id)
    assert not core.is_member(db, iv.interview_group_id, friend.id)  # invited, not added
    assert friend.id in iv.participant_ids
    invs = client.get("/v1/groups/invites/mine", headers=auth(friend)).json()
    assert iv.interview_group_id in {i["group_id"] for i in invs}
    assert client.get("/v1/groups/invites/mine", headers=auth(stranger)).json() == []
