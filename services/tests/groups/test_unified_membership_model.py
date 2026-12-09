"""The merged membership model (integration of the safety lane N2/N14 and the groupsearch lane M10).

One record per (group, person) in `groups_member_records` holds provenance (`via`, `by_user_id`, `link_id`, `chosen`)
and exits (left, removed, banned). These tests pin every merge decision:
- invite-link joins are the younger member's choice but count for the teen rule only after its other conditions;
- an adult who came in through a younger member's link was not "let in" by them;
- a link made by the adult never makes a shared group count;
- removed and banned people cannot use a link (only an admin's own step re-admits them);
- a record written before the current membership began (re-added straight through core) does not describe it;
- the safety lane's via names still work through `record_origin`; `is_removed` covers bans.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from agora.core import groups as core
from agora.modules.groups import api as gapi
from agora.modules.groups import links, service, states
from agora.modules.groups.models import GroupMemberRecord
from agora.modules.moderation import api as mod
from tests.conftest import auth


@pytest.fixture
def connected(monkeypatch):
    pairs: set[frozenset] = set()
    monkeypatch.setattr(service, "are_connected", lambda db, a, b: frozenset((a, b)) in pairs)
    return pairs


def teen(make_user, name="Teen"):
    return make_user(name, age_checked=True, adult_confirmed=False)


def _link(client, admin, gid, max_uses=5):
    r = client.post(f"/v1/groups/{gid}/links", json={"max_uses": max_uses}, headers=auth(admin))
    assert r.status_code == 201, r.text
    return r.json()["token"]


def _age(db, gid, kid_id, adult_id, hours):
    """Backdate the teen's join by `hours` and put the adult in one hour before that."""
    m = core.membership(db, gid, kid_id)
    m.joined_at = m.joined_at - timedelta(hours=hours)
    core.membership(db, gid, adult_id).joined_at = m.joined_at - timedelta(hours=1)
    db.commit()


def test_teen_link_join_counts_only_after_the_other_conditions(client, db, make_user):
    """Review safety #4: the adult must not have been let in by a gatekeeper (here an ordinary member invited them)
    and must predate the teen by 14 days; the host who made the link is a gatekeeper and never counts."""
    host, adult, kid = make_user("Host", age_checked=True), make_user("Adult"), teen(make_user)
    member = make_user("Member", age_checked=True)
    gid = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(host)).json()["id"]
    core.add_member(db, gid, member.id)
    states.record_join(db, gid, member.id, "added", by_user_id=host.id)
    core.add_member(db, gid, adult.id)
    states.record_join(db, gid, adult.id, "invite", by_user_id=member.id)
    db.commit()
    tok = _link(client, host, gid)
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(kid)).status_code == 200
    origin = gapi.membership_origin(db, gid, kid.id)
    assert origin["chosen"] is True and origin["link"] is True and origin["by_user_id"] == host.id
    assert gapi.membership_provenance(db, gid, kid.id)["vetted"] is False
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)  # just joined: the minimum time has not passed
    _age(db, gid, kid.id, adult.id, hours=80)
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)  # adult only an hour before the teen: not enough
    core.membership(db, gid, adult.id).joined_at -= timedelta(days=15)
    db.commit()
    assert mod.teen_pair_allowed(db, adult.id, kid.id)  # the teen's own choice, adult there long before, long enough
    assert not mod.teen_pair_allowed(db, host.id, kid.id)  # the link's maker (a gatekeeper) never counts


def test_link_made_by_the_adult_never_counts(client, db, make_user):
    host, adult, kid = make_user("Host", age_checked=True), make_user("Adult", age_checked=True), teen(make_user)
    gid = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(host)).json()["id"]
    core.add_member(db, gid, adult.id)
    states.record_join(db, gid, adult.id, "added", by_user_id=host.id)
    core.membership(db, gid, adult.id).role = "admin"
    db.commit()
    tok = _link(client, adult, gid)
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(kid)).status_code == 200
    _age(db, gid, kid.id, adult.id, hours=500)
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_adult_joining_through_a_teens_link_is_not_let_in_by_the_teen(client, db, make_user):
    kid, adult = teen(make_user), make_user("Adult", age_checked=True)
    gid = client.post("/v1/groups", json={"name": "Teen club"}, headers=auth(kid)).json()["id"]
    tok = _link(client, kid, gid)
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(adult)).status_code == 200
    theirs = gapi.membership_origin(db, gid, adult.id)
    assert theirs["by_user_id"] == kid.id and theirs["link"] is True
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)  # a link can be forwarded: not a personal let-in
    # whereas approving the adult's own join request is (unchanged safety-lane behaviour)
    gid2 = client.post("/v1/groups", json={"name": "Teen club 2"}, headers=auth(kid)).json()["id"]
    jr = client.post(f"/v1/groups/{gid2}/join-requests", json={"note": ""}, headers=auth(adult)).json()
    assert client.post(f"/v1/groups/{gid2}/join-requests/{jr['id']}/approve", headers=auth(kid)).status_code == 200
    assert mod.teen_pair_allowed(db, adult.id, kid.id)


def test_removed_person_cannot_use_a_link_until_an_admin_lets_them_back(client, db, make_user, connected):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    connected.add(frozenset((admin.id, ann.id)))
    gid = client.post("/v1/groups", json={"name": "Lab", "member_ids": [ann.id]}, headers=auth(admin)).json()["id"]
    tok = _link(client, admin, gid)
    assert client.delete(f"/v1/groups/{gid}/members/{ann.id}", headers=auth(admin)).status_code == 200
    assert gapi.is_removed(db, gid, ann.id)
    assert client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).json()["status"] == "not_allowed"
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann))
    assert r.status_code == 403 and r.json()["detail"] == links.NOT_USABLE
    assert not core.is_member(db, gid, ann.id)
    inv = client.post(f"/v1/groups/{gid}/invites", json={"user_id": ann.id}, headers=auth(admin)).json()["id"]
    assert client.post(f"/v1/groups/invites/{inv}/accept", headers=auth(ann)).status_code == 200
    assert not gapi.is_removed(db, gid, ann.id) and states.state_of(db, gid, ann.id) == "member"


def test_ban_counts_as_removed_for_other_modules(client, db, make_user):
    admin, ann = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(admin)).json()["id"]
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": ann.id}, headers=auth(admin)).status_code == 201
    assert gapi.is_removed(db, gid, ann.id)  # paper rooms and others keep a banned person out too


def test_one_record_per_person_and_old_via_names(db, make_user):
    host, a, b = make_user(), make_user(), make_user()
    g = core.create_group(db, "G", host.id, [a.id])
    gapi.record_origin(db, g.id, host.id, "created", host.id, True)
    gapi.record_origin(db, g.id, a.id, "direct", host.id, False)
    core.add_member(db, g.id, b.id)
    gapi.record_origin(db, g.id, b.id, "join_request", host.id, True)
    assert gapi.membership_origin(db, g.id, a.id)["via"] == "added"
    assert gapi.membership_origin(db, g.id, a.id)["chosen"] is False
    assert gapi.membership_origin(db, g.id, b.id)["via"] == "request"
    states.record_exit(db, g.id, b.id, "removed", acted_by=host.id)
    rows = db.query(GroupMemberRecord).filter_by(group_id=g.id, user_id=b.id).all()
    assert len(rows) == 1 and rows[0].state == "removed" and rows[0].via == "request"


def test_record_from_an_earlier_membership_never_describes_a_later_one(db, make_user):
    host, kid = make_user(), teen(make_user)
    g = core.create_group(db, "G", host.id, [])
    core.add_member(db, g.id, kid.id)
    states.record_join(db, g.id, kid.id, "request", by_user_id=host.id)
    rec = states.get_record(db, g.id, kid.id)
    rec.updated_at = rec.updated_at - timedelta(days=3)
    core.remove_member(db, g.id, kid.id)  # another module removes and re-adds straight through core
    core.add_member(db, g.id, kid.id)
    db.flush()
    assert gapi.membership_origin(db, g.id, kid.id) is None
    assert gapi.membership_provenance(db, g.id, kid.id)["via"] == "unknown"


def test_identical_rejoin_refreshes_the_record(db, make_user):
    host, u = make_user(), make_user()
    g = core.create_group(db, "G", host.id, [])
    core.add_member(db, g.id, u.id)
    states.record_join(db, g.id, u.id, "invite", by_user_id=host.id)
    rec = states.get_record(db, g.id, u.id)
    rec.updated_at = rec.updated_at - timedelta(days=3)
    db.flush()
    core.remove_member(db, g.id, u.id)
    core.add_member(db, g.id, u.id)
    states.record_join(db, g.id, u.id, "invite", by_user_id=host.id)  # same values as before
    assert gapi.membership_origin(db, g.id, u.id)["chosen"] is True
