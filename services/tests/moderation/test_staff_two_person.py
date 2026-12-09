"""Review (safety) #3: the direct staff ban/unban routes used to let ONE moderator ban and unban, bypassing the
two-person rule of the report flow. Now: first staff call proposes, a different staff member confirms."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from agora.core.models import User
from agora.modules.moderation.models import AuditLog, ModAction, Report
from agora.modules.staffaudit.models import StaffAccess
from tests.conftest import auth

BAN = "/v1/account/admin/users/{}/ban"
UNBAN = "/v1/account/admin/users/{}/unban"


def _status(db, uid):
    db.expire_all()
    return db.get(User, uid).status


def test_single_moderator_cannot_ban_or_unban_alone(client, db, make_user, chat, social):
    """The reviewer's probe, inverted: one moderator's ban only proposes."""
    mod, mod2, u = make_user("Mod"), make_user("Mod2"), make_user("Target")
    r = client.post(BAN.format(u.id), json={"reason": "abuse of a minor"}, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["status"] == "awaiting_second"
    assert _status(db, u.id) == "active" and not chat.called("deactivate_user")
    assert client.post(BAN.format(u.id), json={"reason": "again"}, headers=auth(mod, "moderator")).status_code == 403
    assert _status(db, u.id) == "active"
    r = client.post(BAN.format(u.id), json={"reason": "confirmed"}, headers=auth(mod2, "moderator"))
    assert r.status_code == 200 and r.json()["status"] == "banned"
    assert _status(db, u.id) == "banned" and chat.called("deactivate_user") and social.called("suspend_account")
    act = db.scalars(select(ModAction).where(ModAction.user_id == u.id)).one()
    assert act.kind == "ban" and act.actor_id == mod2.id  # appealable like any ban
    # unban: the same rule
    r = client.post(UNBAN.format(u.id), headers=auth(mod2, "moderator"))
    assert r.status_code == 200 and r.json()["status"] == "awaiting_second" and _status(db, u.id) == "banned"
    assert client.post(UNBAN.format(u.id), headers=auth(mod2, "moderator")).status_code == 403
    r = client.post(UNBAN.format(u.id), headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["status"] == "active" and _status(db, u.id) == "active"
    actions = {a.action for a in db.scalars(select(AuditLog))}
    assert {"staff.propose.ban", "report.resolve.ban", "staff.propose.unban", "report.resolve.unban"} <= actions
    staff = [s.action for s in db.scalars(select(StaffAccess).order_by(StaffAccess.created_at))]
    assert staff == ["account.ban_proposed", "account.ban", "account.unban_proposed", "account.unban"]


def test_moderation_unban_route_is_two_person_too(client, db, make_user):
    mod, mod2, u = make_user("Mod"), make_user("Mod2"), make_user("T")
    client.post(BAN.format(u.id), json={"reason": "x"}, headers=auth(mod, "moderator"))
    client.post(BAN.format(u.id), json={"reason": "x"}, headers=auth(mod2, "moderator"))
    assert _status(db, u.id) == "banned"
    r = client.post(f"/v1/moderation/users/{u.id}/unban", headers=auth(mod, "moderator"))
    assert r.json()["status"] == "awaiting_second" and _status(db, u.id) == "banned"
    r = client.post(f"/v1/moderation/users/{u.id}/unban", headers=auth(mod2, "moderator"))
    assert r.json()["status"] == "active" and _status(db, u.id) == "active"


def test_only_admins_act_on_admins_and_nobody_on_themselves(client, db, make_user):
    mod, a1, a2 = make_user("Mod"), make_user("A1"), make_user("A2")
    boss = make_user("Boss", is_admin=True)
    assert client.post(BAN.format(boss.id), json={"reason": "x"}, headers=auth(mod, "moderator")).status_code == 403
    assert client.post(BAN.format(mod.id), json={"reason": "x"}, headers=auth(mod, "moderator")).status_code == 400
    assert client.post(BAN.format(mod.id), json={"reason": "x"}, headers=auth(a1, "admin")).json()["status"] == \
        "awaiting_second"
    assert client.post(BAN.format(mod.id), json={"reason": "x"}, headers=auth(a2, "admin")).json()["status"] == "banned"


def test_stale_proposal_expires_and_cannot_be_confirmed(client, db, make_user):
    mod, mod2, u = make_user("Mod"), make_user("Mod2"), make_user("T")
    client.post(BAN.format(u.id), json={"reason": "x"}, headers=auth(mod, "moderator"))
    rep = db.scalars(select(Report).where(Report.target_user_id == u.id)).one()
    rep.proposed_at = rep.proposed_at - timedelta(days=8)
    db.commit()
    r = client.post(BAN.format(u.id), json={"reason": "x"}, headers=auth(mod2, "moderator"))
    assert r.json()["status"] == "awaiting_second" and _status(db, u.id) == "active"


def test_staff_proposal_shows_in_queue_and_can_be_confirmed_there(client, db, make_user):
    mod, mod2, u = make_user("Mod"), make_user("Mod2"), make_user("T")
    rid = client.post(BAN.format(u.id), json={"reason": "x"}, headers=auth(mod, "moderator")).json()["report_id"]
    q = client.get("/v1/moderation/queue?status=awaiting_second", headers=auth(mod2, "moderator")).json()
    assert rid in {r["id"] for r in q}
    r = client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "ban"}, headers=auth(mod2, "moderator"))
    assert r.status_code == 200 and _status(db, u.id) == "banned"
