from sqlalchemy import select

from agora.core import events
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.config import get_settings
from agora.core.models import User
from agora.modules.account import service
from agora.modules.account.models import AccountProvisioning
from tests.conftest import auth

SECRET = {"X-Agora-Secret": "dev-secret-change-me"}


def new_user(db, **kw):
    u = User(display_name=kw.pop("display_name", "Ann Lee"), email="ann@x.org", status="pending", **kw)
    db.add(u)
    db.flush()
    return u


def test_user_created_provisions_and_is_idempotent(db, chat, social):
    u = new_user(db)
    events.publish(db, "user.created", {"user_id": u.id})
    assert u.zulip_user_id and u.mastodon_account_id is None
    assert not social.called("create_account")  # LIVE-002: the feed engine makes the account at first SSO sign-in
    events.publish(db, "user.created", {"user_id": u.id})
    assert len(chat.called("create_user")) == 1
    prov = db.execute(select(AccountProvisioning)).scalar_one()
    assert (prov.zulip_status, prov.mastodon_status) == ("ok", "not_linked")


def test_failure_recorded_then_retried(db, chat, monkeypatch):
    u = new_user(db)

    def boom(*a):
        raise RuntimeError("zulip down")

    monkeypatch.setattr(chat, "create_user", boom)
    prov = service.provision_user(db, u.id)
    assert prov.zulip_status == "failed" and "zulip down" in prov.zulip_error and prov.mastodon_status == "not_linked"
    assert u.zulip_user_id is None and u.mastodon_account_id is None
    monkeypatch.undo()
    assert service.retry_failed(db) == 1
    assert u.zulip_user_id and prov.zulip_status == "ok" and prov.attempts == 2


def test_agent_not_provisioned(db, chat):
    u = new_user(db, is_agent=True)
    service.provision_user(db, u.id)
    assert not chat.called("create_user") and u.zulip_user_id is None


def test_keycloak_events(client, db, chat):
    body = {"type": "REGISTER", "userId": "kc-1", "details": {"email": "k@x.org", "username": "kay"}}
    assert client.post("/v1/account/keycloak/events", json=body).status_code == 401
    r = client.post("/v1/account/keycloak/events", json=body, headers=SECRET)
    assert r.status_code == 200
    db.expire_all()
    u = db.execute(select(User).where(User.keycloak_sub == "kc-1")).scalar_one()
    assert u.zulip_user_id and u.display_name == "kay"
    client.post("/v1/account/keycloak/events", json=body, headers=SECRET)
    assert len(chat.called("create_user")) == 1
    r = client.post("/v1/account/keycloak/events", json={"type": "DELETE_ACCOUNT", "userId": "kc-1"}, headers=SECRET)
    assert r.json()["deleted"] is True
    db.expire_all()
    assert db.get(User, u.id).status == "deleted"
    assert chat.called("deactivate_user")


def test_me_and_confirm_adult(client, make_user):
    u = make_user(adult_confirmed=False, status="pending")
    r = client.get("/v1/account/me", headers=auth(u))
    assert r.status_code == 200 and r.json()["adult_confirmed"] is False
    assert client.post("/v1/account/confirm-adult", json={"confirm": False}, headers=auth(u)).status_code == 400
    assert client.post("/v1/account/confirm-adult", json={"confirm": True}, headers=auth(u)).json() == {"adult_confirmed": True, "age_checked": True}
    me = client.get("/v1/account/me", headers=auth(u)).json()
    assert me["adult_confirmed"] and me["status"] == "active"


def test_export_collects_modules(client, make_user, monkeypatch):
    u = make_user()
    import sys
    import types

    fake = types.ModuleType("agora.modules.fakemod.api")
    fake.export_user_data = lambda db, uid: {"hello": uid}
    bad = types.ModuleType("agora.modules.badmod.api")
    bad.export_user_data = lambda db, uid: 1 / 0
    monkeypatch.setitem(sys.modules, "agora.modules.fakemod.api", fake)
    monkeypatch.setitem(sys.modules, "agora.modules.badmod.api", bad)
    monkeypatch.setattr("agora.main.discover_modules", lambda: ["account", "fakemod", "badmod", "nomodule"])
    out = client.post("/v1/account/export", headers=auth(u)).json()
    assert out["modules"]["fakemod"] == {"hello": u.id}
    assert out["modules"]["account"]["user"]["email"] == u.email
    assert "badmod" in out["errors"]


def test_delete_me(client, db, make_user, chat, social):
    u = make_user()
    seen = []
    events.subscribe("user.deleted")(lambda db_, p: seen.append(p["user_id"]))
    r = client.delete("/v1/account/me?now=true", headers=auth(u))  # immediate; plain DELETE schedules (test_lifecycle)
    assert r.json() == {"deleted": True, "scheduled": False}
    db.expire_all()
    row = db.get(User, u.id)
    assert row.status == "deleted" and row.email is None and row.display_name == "Deleted user"
    assert u.id in seen
    assert chat.called("deactivate_user")[0][0][0] == u.zulip_user_id
    assert social.called("delete_account")[0][0][0] == u.mastodon_account_id
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 403


def test_ban_unban(client, db, make_user, chat, social):
    mod, target = make_user(), make_user()
    assert client.post(f"/v1/account/admin/users/{target.id}/ban", json={}, headers=auth(mod)).status_code == 403
    r = client.post(f"/v1/account/admin/users/{target.id}/ban", json={"reason": "spam"}, headers=auth(mod, "moderator"))
    assert r.status_code == 200
    db.expire_all()
    assert db.get(User, target.id).status == "banned"
    assert chat.called("deactivate_user") and social.called("suspend_account")
    assert client.get("/v1/account/me", headers=auth(target)).status_code == 403
    assert client.post(f"/v1/account/admin/users/{target.id}/unban", headers=auth(mod, "moderator")).status_code == 200
    db.expire_all()
    assert db.get(User, target.id).status == "active"


def test_ban_event_from_other_module_applies_both(db, make_user, chat, social):
    u = make_user()
    events.publish(db, "user.banned", {"user_id": u.id})
    assert chat.called("deactivate_user") and social.called("suspend_account") and u.status == "banned"


def test_bridges_are_fakes():
    assert get_chat_bridge() and get_social_bridge() and get_settings()


def test_late_chat_account_joins_existing_group_channels(db, chat, monkeypatch, make_user):
    """Review #16: a member added to a group before the chat account existed was never added to its channel."""
    from agora.core.groups import add_member, create_group

    owner = make_user("Owner")
    u = new_user(db)
    monkeypatch.setattr(chat, "create_user", lambda *a: (_ for _ in ()).throw(RuntimeError("zulip down")))
    service.provision_user(db, u.id)
    g = create_group(db, "Reading group", owner.id)
    add_member(db, g.id, u.id)
    assert not [c for c in chat.called("add_channel_members") if c[0][0] == g.zulip_channel_id]
    monkeypatch.undo()
    service.retry_failed(db)
    assert ((g.zulip_channel_id, [u.zulip_user_id]), {}) in chat.called("add_channel_members")


def test_keycloak_register_races_first_sign_in(db, monkeypatch):
    """Review 736d350 #1: the REGISTER webhook loses the insert race to the member's first API call -> no 500."""
    from agora.modules.account import router as acc_router

    winner = User(keycloak_sub="kc-race", email="r@x.org", display_name="Race")
    db.add(winner)
    db.flush()
    real = db.execute
    calls = {"n": 0}

    def first_lookup_misses(stmt, *a, **kw):
        calls["n"] += 1
        res = real(stmt, *a, **kw)
        if calls["n"] == 1:
            class _Miss:
                def scalar_one_or_none(self):
                    return None
            return _Miss()
        return res

    monkeypatch.setattr(db, "execute", first_lookup_misses)
    monkeypatch.setattr(acc_router, "_check_secret", lambda *a: None)
    out = acc_router.keycloak_events({"type": "REGISTER", "userId": "kc-race", "details": {"username": "r"}}, db, None, None)
    assert out == {"ok": True, "user_id": winner.id}
