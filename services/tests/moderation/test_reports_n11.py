"""Third-pass audit N11 (High): moderation could be turned against innocent members and against the admins.

PoCs from /mnt/project-files/agora-audit/third-pass/poc/C/test_poc_c2.py, turned into regressions."""
from sqlalchemy import select

from agora.core.models import User
from agora.modules.moderation.models import AuditLog
from tests.conftest import auth

MOD = "moderator"


def test_poc_report_target_is_bound_by_the_server_not_the_reporter(client, db, make_user):
    rep, x, victim, mod, mod2 = make_user(), make_user(), make_user(), make_user(), make_user()
    r = client.post("/v1/moderation/reports", json={"kind": "user", "target_id": x.id, "reason": "harassment",
                                                     "target_user_id": victim.id}, headers=auth(rep))
    assert r.status_code == 201
    q = client.get("/v1/moderation/queue", headers=auth(mod, MOD)).json()
    assert q[0]["target_user_id"] == x.id and q[0]["claimed_user_id"] == victim.id  # claim kept apart, unverified
    for m in (mod, mod2):
        assert client.post(f"/v1/moderation/queue/{r.json()['id']}/resolve", json={"action": "ban"},
                           headers=auth(m, MOD)).status_code == 200
    db.expire_all()
    assert db.get(User, victim.id).status == "active"  # before the fix: the victim was banned
    assert db.get(User, x.id).status == "banned"


def test_feed_status_report_binds_to_the_real_author(client, db, make_user, social):
    rep, author, victim, mod = make_user(), make_user(), make_user(), make_user()
    social.statuses.append({"id": "s77", "account_id": author.mastodon_account_id, "text": "x"})
    r = client.post("/v1/moderation/reports", json={"kind": "feed_status", "target_id": "s77", "reason": "spam",
                                                     "target_user_id": victim.id}, headers=auth(rep)).json()
    client.post(f"/v1/moderation/queue/{r['id']}/resolve", json={"action": "remove_content"}, headers=auth(mod, MOD))
    from agora.modules.moderation import service

    assert [a.kind for a in service.actions_for(db, author.id)] == ["remove_content"]
    assert service.actions_for(db, victim.id) == []
    # a bound target cannot be swapped by a moderator either
    social.statuses.append({"id": "s78", "account_id": author.mastodon_account_id, "text": "y"})
    r2 = client.post("/v1/moderation/reports", json={"kind": "feed_status", "target_id": "s78", "reason": "spam"},
                     headers=auth(rep)).json()
    assert client.post(f"/v1/moderation/queue/{r2['id']}/resolve", json={"action": "warn", "target_user_id": victim.id},
                       headers=auth(mod, MOD)).status_code == 400


def test_user_report_on_unknown_account_is_refused(client, make_user):
    rep = make_user()
    assert client.post("/v1/moderation/reports", json={"kind": "user", "target_id": "nobody", "reason": "spam"},
                       headers=auth(rep)).status_code == 404


def test_poc_moderator_self_report_cannot_ban_an_admin(client, db, make_user):
    mod, mod2, admin = make_user(), make_user(), make_user(is_admin=True)
    r = client.post("/v1/moderation/reports", json={"kind": "user", "target_id": admin.id, "reason": "spam"},
                    headers=auth(mod, MOD)).json()
    # the reporter cannot act on their own report
    assert client.post(f"/v1/moderation/queue/{r['id']}/resolve", json={"action": "ban"},
                       headers=auth(mod, MOD)).status_code == 403
    # another moderator cannot suspend or ban an admin
    assert client.post(f"/v1/moderation/queue/{r['id']}/resolve", json={"action": "ban"},
                       headers=auth(mod2, MOD)).status_code == 403
    db.expire_all()
    assert db.get(User, admin.id).status == "active"  # before the fix: banned, every admin locked out
    assert client.get("/v1/account/me", headers=auth(admin, "admin")).status_code == 200


def test_ban_needs_two_different_people_and_admin_ban_needs_admins(client, db, make_user):
    rep, bad, mod, admin1, admin2, other_admin = (make_user(), make_user(), make_user(), make_user(is_admin=True),
                                                  make_user(is_admin=True), make_user(is_admin=True))
    rid = client.post("/v1/moderation/reports", json={"kind": "user", "target_id": bad.id, "reason": "spam"},
                      headers=auth(rep)).json()["id"]
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "ban"}, headers=auth(mod, MOD)).json()["status"] \
        == "awaiting_second"
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "ban"}, headers=auth(mod, MOD)).status_code == 403
    db.expire_all()
    assert db.get(User, bad.id).status == "active"
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "ban"},
                       headers=auth(admin1, "admin")).json()["status"] == "resolved"
    db.expire_all()
    assert db.get(User, bad.id).status == "banned"
    # an admin can be banned only by two admins
    rid2 = client.post("/v1/moderation/reports", json={"kind": "user", "target_id": other_admin.id, "reason": "spam"},
                       headers=auth(rep)).json()["id"]
    assert client.post(f"/v1/moderation/queue/{rid2}/resolve", json={"action": "suspend"},
                       headers=auth(admin1, "admin")).json()["status"] == "awaiting_second"
    assert client.post(f"/v1/moderation/queue/{rid2}/resolve", json={"action": "suspend"},
                       headers=auth(mod, MOD)).status_code == 403
    assert client.post(f"/v1/moderation/queue/{rid2}/resolve", json={"action": "suspend"},
                       headers=auth(admin2, "admin")).json()["status"] == "resolved"
    actions = {a.action for a in db.execute(select(AuditLog)).scalars()}
    assert {"report.propose.ban", "report.resolve.ban", "report.propose.suspend", "report.resolve.suspend"} <= actions
