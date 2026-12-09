from datetime import timedelta

from sqlalchemy import select

from agora.core.auth import Principal
from agora.modules.staffaudit import api, service
from agora.modules.staffaudit.models import BreakGlass, StaffAccess
from tests.conftest import auth


def test_ban_records_audit_row_and_member_sees_role_not_identity(client, db, make_user):
    mod, mod2, member, other = make_user("Mod"), make_user("Mod2"), make_user("Member"), make_user("Other")
    r = client.post(f"/v1/account/admin/users/{member.id}/ban", json={"reason": "spam wave reported by Other"},
                    headers=auth(mod2, "moderator"))  # proposes (two-person, review safety #3)
    r = client.post(f"/v1/account/admin/users/{member.id}/ban", json={"reason": "spam wave reported by Other"},
                    headers=auth(mod, "moderator"))
    assert r.status_code == 200, r.text
    rows = db.execute(select(StaffAccess).where(StaffAccess.staff_user_id == mod.id)).scalars().all()
    assert len(rows) == 1 and rows[0].action == "account.ban" and rows[0].staff_user_id == mod.id
    assert rows[0].subject_user_ids == [member.id] and rows[0].role == "moderator"
    db.commit()
    # the banned member cannot log in normally; unban then look
    client.post(f"/v1/account/admin/users/{member.id}/unban", headers=auth(mod2, "moderator"))
    client.post(f"/v1/account/admin/users/{member.id}/unban", headers=auth(mod, "moderator"))
    me = client.get("/v1/staffaudit/me", headers=auth(member)).json()["accesses"]
    assert {a["action"] for a in me} == {"account.ban_proposed", "account.ban", "account.unban_proposed", "account.unban"}
    flat = str(me)
    assert mod.id not in flat and "Other" not in flat  # no staff identity, no free-text reason
    assert all(a["role"] == "moderator" for a in me) and me[0]["reason_given"] in (True, False)
    assert client.get("/v1/staffaudit/me", headers=auth(other)).json()["accesses"] == []


def test_agents_cannot_read_me(client, db, make_user):
    bot = make_user("Bot", is_agent=True)
    assert client.get("/v1/staffaudit/me", headers=auth(bot)).status_code == 403


def test_moderation_queue_view_is_audited(client, db, make_user):
    mod, reporter, target = make_user("Mod"), make_user("R"), make_user("T")
    r = client.post("/v1/moderation/reports", json={"kind": "user", "target_id": target.id, "reason": "spam",
                                                    "target_user_id": target.id}, headers=auth(reporter))
    assert r.status_code == 201, r.text
    assert client.get("/v1/moderation/queue", headers=auth(mod, "moderator")).status_code == 200
    rows = db.execute(select(StaffAccess).where(StaffAccess.action == "moderation.queue_view")).scalars().all()
    assert len(rows) == 1 and set(rows[0].subject_user_ids) == {reporter.id, target.id}
    rid = r.json()["id"]
    client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "warn"}, headers=auth(mod, "moderator"))
    db.expire_all()
    acts = [a["action"] for a in client.get("/v1/staffaudit/me", headers=auth(target)).json()["accesses"]]
    assert "moderation.resolve" in acts and "moderation.queue_view" in acts


def test_transparency_has_counts_only(client, db, make_user):
    admin, member = make_user("A", is_admin=True), make_user("M")
    p = Principal(admin.id, {"admin"})
    api.record(db, p, "account.ban", [member.id], ("user", member.id), "reason naming someone")
    api.record(db, p, "account.ban", [member.id], ("user", member.id))
    api.record(db, p, "moderation.queue_view", [member.id], None)
    db.commit()
    r = client.get("/v1/staffaudit/transparency")
    assert r.status_code == 200
    body = r.json()
    assert body["total_accesses"] == 3
    counts = {(x["action"]): x["count"] for x in body["by_month_action"]}
    assert counts == {"account.ban": 2, "moderation.queue_view": 1}
    flat = r.text
    assert admin.id not in flat and member.id not in flat and "naming" not in flat


def test_non_user_subjects_dropped_and_audited_helper(db, make_user):
    mod, member = make_user("Mod"), make_user("M")
    p = Principal(mod.id, {"moderator"})
    out = api.audited(db, p, "favorloops.review_queue", [{"id": "x", "user_id": member.id, "group_id": "g"},
                                                        {"owner_id": "not-a-user"}])
    assert out[0]["user_id"] == member.id
    row = db.execute(select(StaffAccess)).scalar_one()
    assert row.subject_user_ids == [member.id]


def test_staff_log_admin_only(client, db, make_user):
    admin, mod = make_user("A", is_admin=True), make_user("Mod")
    assert client.get("/v1/staffaudit/log", headers=auth(mod, "moderator")).status_code == 403
    r = client.get("/v1/staffaudit/log", headers=auth(admin))
    assert r.status_code == 200
    assert client.get("/v1/staffaudit/log", headers=auth(admin)).json()[0]["action"] == "staffaudit.log_view"


# ---- break glass ---------------------------------------------------------------------------------------------

def test_break_glass_requires_reason(db, make_user):
    mod, member = make_user("Mod"), make_user("M")
    p = Principal(mod.id, {"moderator"})
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        api.break_glass(db, p, "securemsg.read", [member.id], ("thread", "t1"), "")
    assert e.value.status_code == 400
    row = api.break_glass(db, p, "securemsg.read", [member.id], ("thread", "t1"), "court order 2026-118 reviewed")
    assert row.break_glass_id == "single-person" and row.subject_user_ids == [member.id]


def test_two_person_flow(client, db, make_user, monkeypatch):
    import pytest
    from fastapi import HTTPException

    monkeypatch.setenv("AGORA_STAFF_TWO_PERSON", "1")
    a, b, member, bot = make_user("A"), make_user("B"), make_user("M"), make_user("Bot", is_agent=True)
    body = {"action": "securemsg.read", "subject_user_ids": [member.id], "resource_type": "thread",
            "resource_id": "t1", "reason": "credible threat report, case 42"}
    pa = Principal(a.id, {"moderator"})
    with pytest.raises(HTTPException) as e:  # no grant yet
        api.break_glass(db, pa, "securemsg.read", [member.id], ("thread", "t1"), body["reason"])
    assert e.value.status_code == 403
    assert client.post("/v1/staffaudit/break-glass", json={**body, "reason": "short"},
                       headers=auth(a, "moderator")).status_code == 422
    assert client.post("/v1/staffaudit/break-glass", json=body, headers=auth(bot, "moderator")).status_code == 403
    g = client.post("/v1/staffaudit/break-glass", json=body, headers=auth(a, "moderator")).json()
    assert g["status"] == "pending"
    assert client.get("/v1/staffaudit/break-glass", headers=auth(a, "moderator")).json() == []  # not shown to requester
    assert [x["id"] for x in client.get("/v1/staffaudit/break-glass", headers=auth(b, "moderator")).json()] == [g["id"]]
    assert client.post(f"/v1/staffaudit/break-glass/{g['id']}/approve", headers=auth(a, "moderator")).status_code == 403
    assert client.post(f"/v1/staffaudit/break-glass/{g['id']}/approve", headers=auth(member)).status_code == 403
    r = client.post(f"/v1/staffaudit/break-glass/{g['id']}/approve", headers=auth(b, "moderator"))
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert client.post(f"/v1/staffaudit/break-glass/{g['id']}/approve", headers=auth(b, "moderator")).status_code == 400
    db.expire_all()
    pb = Principal(b.id, {"moderator"})
    with pytest.raises(HTTPException):  # the approver cannot use the requester's grant
        api.break_glass(db, pb, "securemsg.read", [member.id], ("thread", "t1"), body["reason"], g["id"])
    with pytest.raises(HTTPException):  # wrong resource
        api.break_glass(db, pa, "securemsg.read", [member.id], ("thread", "t2"), body["reason"], g["id"])
    row = api.break_glass(db, pa, "securemsg.read", [member.id], ("thread", "t1"), body["reason"], g["id"])
    assert row.break_glass_id == g["id"]
    grant = db.get(BreakGlass, g["id"])
    grant.expires_at = grant.expires_at - timedelta(hours=1)
    db.flush()
    with pytest.raises(HTTPException) as e:
        api.break_glass(db, pa, "securemsg.read", [member.id], ("thread", "t1"), body["reason"], g["id"])
    assert e.value.status_code == 403 and "expired" in e.value.detail
    db.commit()
    me = client.get("/v1/staffaudit/me", headers=auth(member)).json()["accesses"]
    assert any(x["break_glass"] and x["action"] == "securemsg.read" for x in me)


def test_pending_request_expires_before_approval(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_STAFF_TWO_PERSON", "1")
    a, b, member = make_user("A"), make_user("B"), make_user("M")
    g = service.request_grant(db, Principal(a.id, {"moderator"}), "vault.read", [member.id], ("entry", "e1"),
                              "investigating a leak report")
    g.expires_at = g.expires_at - timedelta(hours=1)
    db.commit()
    r = client.post(f"/v1/staffaudit/break-glass/{g.id}/approve", headers=auth(b, "moderator"))
    assert r.status_code == 400 and "expired" in r.json()["detail"]
    assert client.get("/v1/staffaudit/break-glass", headers=auth(b, "moderator")).json() == []
