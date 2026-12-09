"""Signed invite links (Kimi M10): create, preview, accept, expiry, revocation, single/multi use, capacity, bans,
blocks, teen members and provenance. Kimi's list: invalid, expired, revoked, already-member, capacity-full and
minor-restricted invites."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import groups as core
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.modules.groups import api as groups_api
from agora.modules.groups import links
from agora.modules.groups.models import GroupInviteLink
from agora.modules.moderation import service as mod_service
from tests.conftest import auth


def _group(client, admin, **body):
    r = client.post("/v1/groups", json={"name": "Soil lab", "description": "unpublished soil carbon work", **body},
                    headers=auth(admin))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _link(client, admin, gid, **body):
    r = client.post(f"/v1/groups/{gid}/links", json=body, headers=auth(admin))
    assert r.status_code == 201, r.text
    return r.json()


def test_admin_creates_signed_link_and_member_joins(client, db, make_user, chat):
    admin, ann = make_user("Admin", age_checked=True), make_user("Ann", age_checked=True)
    gid = _group(client, admin)
    link = _link(client, admin, gid)
    assert link["max_uses"] == 1 and link["uses"] == 0 and link["status"] == "active"
    assert link["path"] == f"/join/{link['token']}" and link["token"].startswith(link["id"] + ".")
    assert gid not in link["token"]  # the URL carries no group id

    pv = client.get(f"/v1/groups/links/{link['token']}", headers=auth(ann)).json()
    assert pv["status"] == "active" and pv["my_state"] == "none"
    # private group: name and size only; never members, admins, the description or the chat channel
    assert pv["group"] == {"id": None, "name": "Soil lab", "description": "", "member_count": 1, "visibility": "private"}

    r = client.post(f"/v1/groups/links/{link['token']}/accept", headers=auth(ann))
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "member", "group_id": gid}
    assert core.is_member(db, gid, ann.id)
    assert groups_api.membership_provenance(db, gid, ann.id) == {"via": "invite", "by_user_id": admin.id,
                                                                 "link": True, "vetted": False}
    assert groups_api.membership_state(db, gid, ann.id) == "member"
    joined = db.execute(select(EventLog).where(EventLog.type == "group.joined_via_link")).scalars().all()
    assert joined and joined[0].payload["group_id"] == gid


def test_single_use_link_is_used_up(client, make_user):
    admin, a, b = make_user(age_checked=True), make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    tok = _link(client, admin, gid)["token"]
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(a)).status_code == 200
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(b))
    assert r.status_code == 409 and "used up" in r.json()["detail"]
    pv = client.get(f"/v1/groups/links/{tok}", headers=auth(b)).json()
    assert pv["status"] == "used_up" and pv["group"] is None and pv["my_state"] is None


def test_multi_use_link_counts_uses(client, make_user):
    admin = make_user(age_checked=True)
    users = [make_user(age_checked=True) for _ in range(3)]
    gid = _group(client, admin)
    tok = _link(client, admin, gid, max_uses=2)["token"]
    codes = [client.post(f"/v1/groups/links/{tok}/accept", headers=auth(u)).status_code for u in users]
    assert codes == [200, 200, 409]
    listed = client.get(f"/v1/groups/{gid}/links", headers=auth(admin)).json()
    assert listed[0]["uses"] == 2 and listed[0]["status"] == "used_up"


def test_invalid_and_forged_tokens_are_404(client, make_user):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    link = _link(client, admin, gid)
    forged = link["id"] + "." + "A" * 32
    for tok in ("nope", forged, link["id"], "." + link["token"].split(".")[1], "x" * 300):
        assert client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).status_code == 404
        assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann)).status_code == 404
    # a raw group id is not a token either
    assert client.post(f"/v1/groups/links/{gid}/accept", headers=auth(ann)).status_code == 404


def test_expired_link_refused_and_preview_shows_no_group(client, db, make_user):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    link = _link(client, admin, gid, expires_in_hours=1)
    row = db.get(GroupInviteLink, link["id"])
    row.expires_at = utcnow() - timedelta(seconds=1)  # the signature covers the expiry: re-sign as the server would
    db.commit()
    tok = links.token_for(row)
    pv = client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).json()
    assert pv["status"] == "expired" and pv["group"] is None
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann))
    assert r.status_code == 409 and "expired" in r.json()["detail"]
    # moving the expiry without the server key breaks the signature: the old token is now invalid
    assert client.get(f"/v1/groups/links/{link['token']}", headers=auth(ann)).status_code == 404


def test_revoked_link_refused(client, make_user):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    link = _link(client, admin, gid, max_uses=10)
    r = client.delete(f"/v1/groups/{gid}/links/{link['id']}", headers=auth(admin))
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert client.get(f"/v1/groups/links/{link['token']}", headers=auth(ann)).json()["status"] == "revoked"
    r = client.post(f"/v1/groups/links/{link['token']}/accept", headers=auth(ann))
    assert r.status_code == 409 and "revoked" in r.json()["detail"]


def test_already_member_and_capacity_full(client, make_user):
    admin, ann, bo = make_user(age_checked=True), make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin, max_members=2)
    tok = _link(client, admin, gid, max_uses=5)["token"]
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann)).status_code == 200
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann))
    assert r.status_code == 409 and r.json()["detail"] == "already a member"
    pv = client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).json()
    assert pv["my_state"] == "member" and pv["group"]["id"] == gid and pv["group"]["description"]
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(bo))
    assert r.status_code == 409 and "full" in r.json()["detail"]
    # a refused join does not spend a use
    assert client.get(f"/v1/groups/{gid}/links", headers=auth(admin)).json()[0]["uses"] == 1


def test_only_admins_manage_links(client, make_user):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    link = _link(client, admin, gid, max_uses=5)
    client.post(f"/v1/groups/links/{link['token']}/accept", headers=auth(ann))
    assert client.post(f"/v1/groups/{gid}/links", json={}, headers=auth(ann)).status_code == 403
    assert client.get(f"/v1/groups/{gid}/links", headers=auth(ann)).status_code == 403
    assert client.delete(f"/v1/groups/{gid}/links/{link['id']}", headers=auth(ann)).status_code == 403
    for bad in ({"max_uses": 0}, {"max_uses": 51}, {"expires_in_hours": 0}, {"expires_in_hours": 24 * 31}):
        assert client.post(f"/v1/groups/{gid}/links", json=bad, headers=auth(admin)).status_code == 422


def test_minor_restricted_and_teen_choice(client, db, make_user):
    """Minor-restricted: an account without the 13+ check (or an AI agent) cannot redeem. A 13-17 member can: joining
    is their own choice, recorded as an `invite` by the link creator and not vetted for the teen rule."""
    admin = make_user(age_checked=True)
    unchecked = make_user("Unchecked", adult_confirmed=False, age_checked=False)
    teen = make_user("Teen", adult_confirmed=False, age_checked=True)
    agent = make_user("Bot", is_agent=True, owner_user_id=admin.id)
    gid = _group(client, admin)
    tok = _link(client, admin, gid, max_uses=5)["token"]
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(unchecked)).status_code == 403
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(agent)).status_code == 403
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(teen)).status_code == 200
    prov = groups_api.membership_provenance(db, gid, teen.id)
    assert prov["via"] == "invite" and prov["by_user_id"] == admin.id and prov["vetted"] is False
    assert client.get(f"/v1/groups/{gid}/links", headers=auth(admin)).json()[0]["uses"] == 1


def test_banned_and_blocked_people_cannot_redeem(client, db, make_user):
    admin, ann, cy = make_user(age_checked=True), make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    tok = _link(client, admin, gid, max_uses=5)["token"]
    assert client.post(f"/v1/groups/{gid}/bans", json={"user_id": ann.id}, headers=auth(admin)).status_code == 201
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann))
    assert r.status_code == 403 and r.json()["detail"] == links.NOT_USABLE
    assert client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).json()["status"] == "not_allowed"
    mod_service.block(db, admin.id, cy.id)  # a member blocked cy: same answer, never says who
    db.commit()
    r = client.post(f"/v1/groups/links/{tok}/accept", headers=auth(cy))
    assert r.status_code == 403 and r.json()["detail"] == links.NOT_USABLE
    assert client.get(f"/v1/groups/{gid}/links", headers=auth(admin)).json()[0]["uses"] == 0


def test_public_group_preview_shows_description(client, make_user):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin, visibility="public")
    tok = _link(client, admin, gid)["token"]
    g = client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).json()["group"]
    assert g["description"] == "unpublished soil carbon work" and g["visibility"] == "public"


def test_failed_member_add_rolls_back_the_use(client, db, make_user, monkeypatch):
    """Failure injection: the membership write fails after the use was taken; the route's transaction rolls back,
    so the link still has its use and nobody joined."""
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    tok = _link(client, admin, gid)["token"]

    def boom(*a, **k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(core, "add_member", boom)
    with pytest.raises(RuntimeError):
        client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann))
    monkeypatch.undo()
    db.expire_all()
    assert not core.is_member(db, gid, ann.id)
    assert client.post(f"/v1/groups/links/{tok}/accept", headers=auth(ann)).status_code == 200


def test_secret_rotation_voids_links(client, make_user, monkeypatch):
    admin, ann = make_user(age_checked=True), make_user(age_checked=True)
    gid = _group(client, admin)
    tok = _link(client, admin, gid)["token"]
    from agora.core.config import get_settings

    monkeypatch.setattr(get_settings(), "secrets_key", "rotated-" + "k" * 40)
    assert client.get(f"/v1/groups/links/{tok}", headers=auth(ann)).status_code == 404


def test_events_do_not_carry_tokens(client, db, make_user):
    admin = make_user(age_checked=True)
    gid = _group(client, admin)
    tok = _link(client, admin, gid)["token"]
    sig = tok.split(".")[1]
    for e in db.execute(select(EventLog)).scalars():
        assert sig not in str(e.payload)
