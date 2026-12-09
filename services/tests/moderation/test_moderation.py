from agora.core import events
from agora.core.models import EventLog, User
from agora.modules.moderation import api
from agora.modules.moderation.filter import check_text, set_classifier
from tests.conftest import auth

MOD = "moderator"


def _events(db, t):
    return [e.payload for e in db.query(EventLog).filter(EventLog.type == t)]


def test_block_flow(client, db, make_user, chat, social):
    a, b = make_user(), make_user()
    r = client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    assert r.status_code == 201
    client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))  # idempotent
    assert [x["blocked_id"] for x in client.get("/v1/moderation/blocks", headers=auth(a)).json()] == [b.id]
    assert chat.called("set_muted") and chat.called("set_muted")[0][0] == (a.zulip_user_id, b.zulip_user_id, True)
    assert social.called("block")
    db.expire_all()
    assert _events(db, "moderation.blocked") == [{"blocker_id": a.id, "blocked_id": b.id}]
    assert api.is_blocked(db, a.id, b.id) and api.is_blocked(db, b.id, a.id)
    assert api.blocked_ids(db, b.id) == {a.id}
    assert client.post(f"/v1/moderation/blocks/{a.id}", headers=auth(a)).status_code == 400
    assert client.post("/v1/moderation/blocks/nope", headers=auth(a)).status_code == 404
    assert client.delete(f"/v1/moderation/blocks/{b.id}", headers=auth(a)).json() == {"removed": True}
    assert chat.called("set_muted")[-1][0][2] is False
    db.expire_all()
    assert not api.is_blocked(db, a.id, b.id)


def test_report_queue_and_resolve_ban_appeal(client, db, make_user, chat, social):
    rep, bad, mod, mod2, mod3 = make_user(), make_user(), make_user(), make_user(), make_user()
    r = client.post("/v1/moderation/reports", headers=auth(rep),
                    json={"kind": "user", "target_id": bad.id, "reason": "harassment", "details": "x", "evidence_ids": ["m1"]})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert "reporter_id" not in r.json()
    assert client.get("/v1/moderation/queue", headers=auth(rep)).status_code == 403
    q = client.get("/v1/moderation/queue", headers=auth(mod, MOD)).json()
    assert q[0]["id"] == rid and q[0]["target_user_id"] == bad.id
    assert client.post(f"/v1/moderation/queue/{rid}/assign", headers=auth(mod, MOD)).json()["status"] == "assigned"
    res = client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod, MOD), json={"action": "ban", "note": "n"})
    assert res.json()["status"] == "awaiting_second" and res.json()["proposed_by"] == mod.id  # two-person ban (N11)
    db.expire_all()
    assert db.get(User, bad.id).status == "active"
    res = client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod2, MOD), json={"action": "ban", "note": "n"})
    assert res.json()["status"] == "resolved"
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod, MOD), json={"action": "dismiss"}).status_code == 409
    db.expire_all()
    assert db.get(User, bad.id).status == "banned"
    assert chat.called("deactivate_user")[0][0] == (bad.zulip_user_id,)
    assert social.called("suspend_account")
    assert _events(db, "user.banned")[0]["user_id"] == bad.id
    actions = client.get("/v1/moderation/me/actions", headers=auth(bad))
    assert actions.status_code == 200  # banned users reach their actions and appeals (get_principal_allow_banned)
    assert client.get("/v1/account/me", headers=auth(bad)).status_code == 403  # but nothing else
    from agora.modules.moderation import service
    act = service.actions_for(db, bad.id)[0]
    ap = service.file_appeal(db, bad.id, act.id, "sorry")
    db.commit()
    try:
        service.file_appeal(db, bad.id, act.id, "again")
        raise AssertionError("second appeal allowed")
    except Exception as e:  # noqa: BLE001
        assert getattr(e, "status_code", None) == 409
    assert len(client.get("/v1/moderation/appeals", headers=auth(mod, MOD)).json()) == 1
    # the proposer and the confirmer of the ban may not decide its appeal
    for m in (mod, mod2):
        assert client.post(f"/v1/moderation/appeals/{ap.id}/decide", headers=auth(m, MOD), json={"overturn": True}).status_code == 403
    d = client.post(f"/v1/moderation/appeals/{ap.id}/decide", headers=auth(mod3, MOD), json={"overturn": True})
    assert d.json()["status"] == "overturned"
    db.expire_all()
    assert db.get(User, bad.id).status == "active"
    assert _events(db, "user.unbanned")
    actions = [a["action"] for a in client.get("/v1/moderation/audit", headers=auth(mod, MOD)).json()]
    assert {"report.resolve.ban", "report.assign", "appeal.overturned", "user.unban"} <= set(actions)


def test_warn_dismiss_and_validation(client, db, make_user):
    rep, bad, mod = make_user(), make_user(), make_user()
    bad_kind = client.post("/v1/moderation/reports", headers=auth(rep), json={"kind": "x", "target_id": "1", "reason": "spam"})
    assert bad_kind.status_code == 422
    assert client.post("/v1/moderation/reports", headers=auth(rep), json={"kind": "user", "target_id": rep.id, "reason": "spam"}).status_code == 400
    rid = client.post("/v1/moderation/reports", headers=auth(rep),
                      json={"kind": "chat_message", "target_id": "m9", "reason": "spam", "target_user_id": bad.id}).json()["id"]
    # a chat message is not bound by the server: the reporter's claim is never acted on; the moderator names the author
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod, MOD), json={"action": "warn"}).status_code == 400
    assert client.post(f"/v1/moderation/queue/{rid}/resolve", headers=auth(mod, MOD),
                       json={"action": "warn", "target_user_id": bad.id}).status_code == 200
    db.expire_all()
    assert db.get(User, bad.id).status == "active"
    assert _events(db, "notify")[0]["kind"] == "moderation.warning"
    rid2 = client.post("/v1/moderation/reports", headers=auth(rep), json={"kind": "other", "target_id": "z", "reason": "other"}).json()["id"]
    assert client.post(f"/v1/moderation/queue/{rid2}/resolve", headers=auth(mod, MOD), json={"action": "ban"}).status_code == 400
    assert client.post(f"/v1/moderation/queue/{rid2}/resolve", headers=auth(mod, MOD), json={"action": "dismiss"}).status_code == 200


def test_report_rate_limit(client, make_user):
    a = make_user()
    codes = [client.post("/v1/moderation/reports", headers=auth(a), json={"kind": "other", "target_id": str(i), "reason": "spam"}).status_code
             for i in range(21)]
    assert codes[:20] == [201] * 20 and codes[20] == 429


def test_auto_flag_from_events(db, make_user):
    u = make_user()
    events.publish(db, "chat.message", {"message_id": "m1", "user_id": u.id, "text": "hello colleagues"})
    events.publish(db, "chat.message", {"message_id": "m2", "user_id": u.id, "text": "you should kill yourself"})
    events.publish(db, "feed.status", {"status_id": "s1", "user_id": u.id, "text": "free crypto http://a.io http://a.io"})
    events.publish(db, "feed.status", {"status_id": "s1", "user_id": u.id, "text": "free crypto http://a.io http://a.io"})
    db.commit()
    from agora.modules.moderation.models import Report
    rows = db.query(Report).order_by(Report.target_id).all()
    assert [(r.target_kind, r.target_id, r.source) for r in rows] == [("chat_message", "m2", "auto"), ("feed_status", "s1", "auto")]
    assert "you should" not in rows[0].details  # reason codes only, never the text


def test_filter():
    assert check_text("Anyone want to discuss the Bayesian methods paper? Email me at a@b.org") == (True, [])
    assert check_text("") == (True, [])
    ok, why = check_text("see http://x.io http://x.io")
    assert not ok and why == ["spam:repeated_links"]
    ok, why = check_text("Add me on telegram, a@b.org")
    assert not ok and "contact_harvesting" in why
    assert not check_text("call +1 555 123 4567 or mail a@b.org")[0]
    assert check_text("my number is +44 20 7946 0958")[0]
    assert not check_text("KYS")[0]
    assert check_text("the skys are clear")[0]
    assert check_text("buy " * 20)[1] == ["spam:repeated_text"]
    set_classifier(lambda t: ["toxic"] if "meh" in t else [])
    try:
        assert check_text("meh") == (False, ["classifier:toxic"])
    finally:
        set_classifier(None)
    assert check_text("meh")[0]
    set_classifier(lambda t: 1 / 0)
    try:
        assert check_text("fine")[0]
    finally:
        set_classifier(None)


def test_allow_action_window(db, monkeypatch):
    from datetime import timedelta

    from agora.core.ids import utcnow
    from agora.modules.moderation import service
    assert [api.allow_action(db, "u", "x", 2, 60) for _ in range(3)] == [True, True, False]
    assert api.allow_action(db, "v", "x", 2, 60)
    later = utcnow() + timedelta(seconds=61)
    monkeypatch.setattr(service, "utcnow", lambda: later)
    assert api.allow_action(db, "u", "x", 2, 60)


def test_policy_public_and_api_report_export_and_delete(client, db, make_user):
    p = client.get("/v1/moderation/policy").json()
    assert p["minimum_age"] == 13 and p["contact_email"]
    a, b = make_user(), make_user()
    rid = api.report(db, a.id, "group", "g1", "spam", "bad group")
    api.report(db, b.id, "user", a.id, "spam")
    client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    db.commit()
    data = api.export_user_data(db, a.id)
    assert data["blocks"][0]["blocked_id"] == b.id and data["reports_filed"][0]["id"] == rid
    events.publish(db, "user.deleted", {"user_id": a.id})
    db.commit()
    assert api.export_user_data(db, a.id)["blocks"] == []
    assert api.export_user_data(db, a.id)["reports_filed"] == []
    assert not api.is_blocked(db, a.id, b.id)
