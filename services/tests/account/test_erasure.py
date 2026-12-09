"""Audit H4: account deletion is a tracked, per-step, retryable erasure that also deletes the Keycloak identity and
scrubs the chat account; it reports "deleted" only when every step is done."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from agora.core import events, sideeffects
from agora.core.models import User
from agora.modules.account import api, erasure
from agora.modules.account.models import AccountErasureStep
from agora.modules.security import keycloak
from tests.conftest import auth


@pytest.fixture
def kc():
    fake = keycloak.FakeKeycloakAdmin(seed=False)
    keycloak.set_admin(fake)
    yield fake
    keycloak.set_admin(None)


@pytest.fixture
def broken_module():
    """A module whose user.deleted handler fails once with a database-style error after writing something."""
    state = {"fail": True, "ran": 0}

    def on_deleted(db, payload):
        state["ran"] += 1
        if state["fail"]:
            raise RuntimeError("module down")

    on_deleted.__qualname__ = "broken_on_deleted"
    events.subscribe("user.deleted")(on_deleted)
    yield state
    events._handlers["user.deleted"].remove(on_deleted)


def _steps(db, er):
    return {s.step: s for s in db.scalars(select(AccountErasureStep).where(AccountErasureStep.erasure_id == er.id))}


def test_erasure_runs_every_step_and_completes(db, make_user, chat, social, kc):
    u = make_user(keycloak_sub="kc-del")
    er = erasure.start(db, u.id)
    assert er is not None and er.status == "in_progress" and u.status == "deleted" and u.email is None
    steps = _steps(db, er)
    assert {"chat.scrub", "feed.delete", "keycloak.delete"} <= set(steps)
    assert sum(1 for s in steps.values() if s.kind == "module") == len(events.handlers_for("user.deleted"))
    assert all(s.status == "done" for s in steps.values() if s.kind == "module")
    assert not kc.deleted and not chat.called("deactivate_user")  # network only after commit
    sideeffects.drain(db)
    assert "kc-del" in kc.deleted
    assert chat.called("deactivate_user")[0][0][0] == u.zulip_user_id
    assert ((u.zulip_user_id, {"full_name": "Deleted user"}), {}) in chat.called("update_profile")
    assert social.called("delete_account")[0][0][0] == u.mastodon_account_id
    db.refresh(er)
    assert er.status == "complete" and er.completed_at is not None
    assert api.erasure_status(db, u.id)["deleted"] is True


def test_a_failing_module_does_not_abort_the_rest_and_is_retried(db, make_user, chat, social, kc, broken_module):
    u = make_user(keycloak_sub="kc-fail")
    er = erasure.start(db, u.id)
    sideeffects.drain(db)
    steps = _steps(db, er)
    bad = next(s for name, s in steps.items() if name.endswith("broken_on_deleted"))
    assert bad.status == "failed" and bad.error == "RuntimeError" and "module down" not in bad.error
    assert all(s.status == "done" for s in steps.values() if s is not bad)
    db.refresh(er)
    assert er.status == "in_progress"  # never reported deleted while a step is missing
    assert api.erasure_status(db, u.id)["deleted"] is False
    broken_module["fail"] = False
    assert api.retry_erasures(db) == {"in_progress": 0, "completed": 1}
    db.refresh(er)
    assert er.status == "complete" and broken_module["ran"] == 2


def test_network_failure_is_retried_through_the_outbox(db, make_user, chat, social, kc, monkeypatch):
    u = make_user(keycloak_sub="kc-net")

    def down(sub):
        raise keycloak.KeycloakUnavailable("DELETE 503")

    monkeypatch.setattr(kc, "delete_user", down)
    er = erasure.start(db, u.id)
    sideeffects.drain(db)
    st = _steps(db, er)["keycloak.delete"]
    assert st.status == "pending"
    view = erasure.describe(db, er, staff=True)
    kc_view = next(s for s in view["steps"] if s["step"] == "keycloak.delete")
    assert kc_view["outbox_status"] == "pending" and kc_view["outbox_error"] == "KeycloakUnavailable"
    # the outbox gives up after MAX_ATTEMPTS; the erasure job re-enqueues the dead step
    se = db.get(sideeffects.SideEffect, st.side_effect_id)
    se.status = "dead"
    db.flush()
    monkeypatch.undo()
    erasure.retry(db, er)
    sideeffects.drain(db)
    db.refresh(er)
    assert er.status == "complete" and "kc-net" in kc.deleted


def test_keycloak_initiated_deletion_skips_the_keycloak_call(client, db, make_user, kc):
    from agora.modules.account.router import handle_keycloak_event

    u = make_user(keycloak_sub="kc-self")
    out = handle_keycloak_event(db, {"type": "DELETE_ACCOUNT", "userId": "kc-self"})
    assert out["started"] is True
    sideeffects.drain(db)
    assert "kc-self" not in kc.deleted and erasure.for_user(db, u.id).status == "complete"


def test_receipt_hides_personal_data_and_staff_view_lists_it(client, db, make_user, kc):
    u, mod = make_user(keycloak_sub="kc-r", email="secret@example.org"), make_user()
    r = client.delete("/v1/account/me?now=true", headers=auth(u)).json()
    receipt = client.get(f"/v1/account/erasures/{r['erasure_id']}").json()
    assert receipt["status"] == "complete" and "secret@example.org" not in str(receipt) and u.id not in str(receipt)
    assert client.get("/v1/account/erasures/nope").status_code == 404
    assert client.get("/v1/account/admin/erasures?status=all", headers=auth(mod)).status_code == 403
    rows = client.get("/v1/account/admin/erasures?status=all", headers=auth(mod, "moderator")).json()
    assert rows[0]["user_id"] == u.id and rows[0]["source"] == "member"
    assert client.post(f"/v1/account/admin/erasures/{r['erasure_id']}/retry",
                       headers=auth(mod, "moderator")).status_code == 403
    assert client.post(f"/v1/account/admin/erasures/{r['erasure_id']}/retry",
                       headers=auth(mod, "admin")).json()["status"] == "complete"


def test_delete_twice_is_refused_and_unknown_user_is_none(db, make_user, kc):
    u = make_user()
    assert erasure.start(db, u.id) is not None
    assert erasure.start(db, u.id) is None and erasure.start(db, "missing") is None
    assert db.get(User, u.id).status == "deleted"


def test_chat_scrub_uses_bridge_scrub_when_available(db, make_user, chat, monkeypatch, kc):
    seen = []
    monkeypatch.setattr(chat, "scrub_user", lambda zid, **kw: seen.append((zid, kw)) or {"email_changed": True},
                        raising=False)
    monkeypatch.setenv("AGORA_ERASURE_DELETE_CHAT_MESSAGES", "1")
    u = make_user()
    erasure.start(db, u.id)
    sideeffects.drain(db)
    assert seen and seen[0][0] == u.zulip_user_id and seen[0][1]["delete_messages"] is True
    assert seen[0][1]["tombstone"].endswith("@users.agora.invalid")
