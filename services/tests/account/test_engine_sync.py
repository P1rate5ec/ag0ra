"""Kimi C6: ban, suspend, deactivate, unban and reactivate reach the chat and feed engines through durable,
retried, state-converging outbox rows; nothing reports the engines updated before they are."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from agora.core import events, sideeffects
from agora.core.ids import utcnow
from agora.core.models import User
from agora.modules.account import api, lifecycle, remote, service
from agora.modules.account.models import AccountErasure
from tests.conftest import auth


def _rows(db, user_id):
    return list(db.scalars(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == remote.KIND,
                                                                sideeffects.SideEffect.key.like(f"%{user_id}%"))))


def _run_all_due(db):
    return sideeffects.run_pending(db, due_before=utcnow() + timedelta(days=3650))


def test_ban_engine_failure_is_retried_and_reported_until_it_succeeds(db, make_user, chat, social, monkeypatch):
    u = make_user()

    def down(_id):
        raise ConnectionError("chat engine down")

    monkeypatch.setattr(chat, "deactivate_user", down)
    service.ban(db, u.id, "spam", None)
    assert u.status == "banned"
    _run_all_due(db)
    st = api.engine_status(db, u.id)
    assert st["in_sync"] is False and st["chat"]["state"] == "pending" and st["chat"]["error"] == "ConnectionError"
    assert st["feed"]["state"] == "in_sync" and social.called("suspend_account")
    monkeypatch.undo()
    _run_all_due(db)
    assert chat.called("deactivate_user")[-1][0][0] == u.zulip_user_id
    assert api.engine_status(db, u.id)["in_sync"] is True


def test_dead_engine_row_is_requeued_by_the_reconcile_job(db, make_user, chat, social, monkeypatch):
    u = make_user()
    monkeypatch.setattr(social, "suspend_account", lambda _id: (_ for _ in ()).throw(TimeoutError()))
    service.ban(db, u.id, "", None)
    for _ in range(sideeffects.MAX_ATTEMPTS):
        _run_all_due(db)
    assert api.engine_status(db, u.id)["feed"]["state"] == "dead"
    monkeypatch.undo()
    assert api.reconcile_engines(db) == {"requeued": 1}
    assert api.reconcile_engines(db) == {"requeued": 0}  # the fresh row is pending: not queued twice
    _run_all_due(db)
    assert social.called("suspend_account") and api.engine_status(db, u.id)["in_sync"] is True


def test_rows_converge_to_the_current_status_even_out_of_order(db, make_user, chat, social, monkeypatch):
    """Ban fails, then an unban succeeds; when the ban row is retried it must not re-ban the engines."""
    u = make_user()
    fail = {"on": True}
    real = chat.deactivate_user

    def flaky(_id):
        if fail["on"]:
            raise ConnectionError()
        return real(_id)

    monkeypatch.setattr(chat, "deactivate_user", flaky)
    service.ban(db, u.id, "", None)
    _run_all_due(db)  # ban row for chat now pending with a retry
    service.unban(db, u.id, None)
    fail["on"] = False
    _run_all_due(db)
    assert u.status == "active"
    assert not chat.called("deactivate_user")  # the stale ban row applied the CURRENT state: active
    assert chat.called("reactivate_user") and social.called("unsuspend_account")
    assert api.engine_status(db, u.id)["in_sync"] is True


def test_deactivate_reports_engines_pending_then_in_sync(client, db, make_user, chat, social):
    u = make_user()
    out = lifecycle.deactivate(db, u.id)
    assert out["engines"]["in_sync"] is False and out["engines"]["chat"]["state"] == "pending"
    sideeffects.drain(db)
    assert api.engine_status(db, u.id)["in_sync"] is True


def test_ban_route_and_staff_engine_routes(client, db, make_user, chat, social):
    mod, admin, target = make_user(), make_user(), make_user()
    client.post(f"/v1/account/admin/users/{target.id}/ban", json={"reason": "x"}, headers=auth(admin, "admin"))
    r = client.post(f"/v1/account/admin/users/{target.id}/ban", json={"reason": "x"}, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and "engines" in r.json()
    view = client.get(f"/v1/account/admin/users/{target.id}/engines", headers=auth(mod, "moderator")).json()
    assert view["in_sync"] is True  # the route committed, so the outbox ran after commit
    assert client.get(f"/v1/account/admin/users/{target.id}/engines", headers=auth(target)).status_code == 403
    r = client.post(f"/v1/account/admin/users/{target.id}/engines/resync", headers=auth(admin, "admin"))
    assert r.status_code == 200


def test_deleted_account_rows_do_nothing(db, make_user, chat, social):
    u = make_user()
    service.ban(db, u.id, "", None)
    u.status = "deleted"
    db.flush()
    sideeffects.drain(db)
    assert not chat.called("deactivate_user") and not social.called("suspend_account")


def test_failed_lifecycle_subscriber_is_retried_durably(db, make_user, chat, social):
    """A user.banned subscriber that fails is re-run from the outbox (ids only) until it succeeds."""
    seen: list[dict] = []
    state = {"fail": True}

    def flaky_sub(d, p):
        if state["fail"]:
            raise RuntimeError("down")
        seen.append(p)

    flaky_sub.__qualname__ = "kcore_flaky_sub"
    events.subscribe("user.banned")(flaky_sub)
    try:
        u = make_user()
        service.ban(db, u.id, "private reason text", None)
        retry = db.scalar(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == events.RETRY_KIND))
        assert retry is not None and "private reason text" not in str(retry.payload)
        _run_all_due(db)
        db.refresh(retry)
        assert retry.status == "pending" and retry.attempts == 1
        state["fail"] = False
        _run_all_due(db)
        db.refresh(retry)
        assert retry.status == "done" and seen and seen[0]["user_id"] == u.id
    finally:
        events._handlers["user.banned"].remove(flaky_sub)


def test_erasure_phase_and_single_completion(db, make_user, chat, social):
    from agora.modules.account import erasure

    erased: list[str] = []

    def on_erased(d, p):
        erased.append(p["erasure_id"])

    state = {"fail": True}

    def broken(d, p):
        if state["fail"]:
            raise RuntimeError("x")

    broken.__qualname__ = "kcore_broken_erasure"
    events.subscribe("account.erased")(on_erased)
    events.subscribe("user.deleted")(broken)
    try:
        u = make_user()
        er = erasure.start(db, u.id)
        sideeffects.drain(db)
        assert erasure.describe(db, er)["phase"] == "deleting_with_errors"
        assert erasure.describe(db, er)["deleted"] is False
        state["fail"] = False
        erasure.retry(db, er)
        erasure.retry(db, er)
        assert erasure.describe(db, er)["phase"] == "complete" and erased == [er.id]
        assert db.get(AccountErasure, er.id).status == "complete"
        assert db.get(User, u.id).status == "deleted"
    finally:
        events._handlers["account.erased"].remove(on_erased)
        events._handlers["user.deleted"].remove(broken)
