"""Third-pass audit regressions for the identity lane: N5 (age gate holes) and N16 (fresh sign-in for export and
instant delete). Each test failed before the fix (see the comment on it) and passes after."""
from __future__ import annotations

import time
from datetime import date

import pytest

from agora.core.auth import AGE_CHECK_DETAIL, UNCHECKED_ROUTES
from agora.core.models import User
from agora.modules.account import agegate
from agora.modules.requests.models import ConnectRequest
from tests.account import route_tiers
from tests.byoagent.test_byoagent import call, mk
from tests.conftest import auth


def _uncheck(db, user: User) -> None:
    """The state migration c4e8a1f2b9d3 leaves an unproven account in (or a member who never did the check)."""
    user.age_checked, user.adult_confirmed = False, False
    db.commit()


# ---- N5 (c): core reads were reachable with only a sign-in --------------------------------------------------------
CORE_READS = [("GET", "/v1/profile/me"), ("GET", "/v1/matching/suggestions"), ("GET", "/v1/feed/home"),
              ("GET", "/v1/groups"), ("GET", "/v1/requests/incoming"), ("GET", "/v1/feed/suggestions"),
              ("GET", "/v1/notifications"), ("GET", "/v1/byoagent/approvals")]


@pytest.mark.parametrize("method,path", CORE_READS)
def test_unchecked_human_cannot_read_core(method, path, client, make_user, monkeypatch):
    # Before: 200 for an account that never passed (or failed) the age check (PoC B/test_poc.py, lane id A6).
    if path.startswith("/v1/byoagent/"):
        monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # off at launch (404 then); the age gate must hold when on
    kid = make_user("Kid", adult_confirmed=False)
    r = client.request(method, path, headers=auth(kid))
    assert r.status_code == 403 and r.json()["detail"] == AGE_CHECK_DETAIL, (path, r.status_code, r.text[:200])


def test_unchecked_human_reaches_only_the_allow_list(client, make_user):
    kid = make_user("Kid", adult_confirmed=False)
    assert client.get("/v1/account/me", headers=auth(kid)).status_code == 200
    r = client.post("/v1/account/confirm-age", json={"birth_date": f"{date.today().year - 20}-01-01"}, headers=auth(kid))
    assert r.status_code == 200 and r.json() == {"age_checked": True, "adult_confirmed": True}
    assert client.get("/v1/profile/me", headers=auth(kid)).status_code != 403  # passes the front door now
    assert ("POST", "/v1/account/confirm-age") in UNCHECKED_ROUTES and len(UNCHECKED_ROUTES) == 8


def test_refused_under_13_is_locked_out(client, make_user):
    kid = make_user("Kid", adult_confirmed=False)
    r = client.post("/v1/account/confirm-age", json={"birth_date": f"{date.today().year - 10}-01-01"}, headers=auth(kid))
    assert r.status_code == 403
    assert client.get("/v1/groups", headers=auth(kid)).status_code == 403
    assert client.delete("/v1/account/me", headers=auth(kid)).status_code == 200  # may still remove the account


def test_agents_are_not_age_gated(client, make_user):
    bot = make_user("Bot", is_agent=True, adult_confirmed=False)
    assert client.get("/v1/groups", headers=auth(bot)).status_code == 200


# ---- N5 (d): Connect-your-AI approval used require_human ---------------------------------------------------------
def test_byoagent_approval_needs_the_age_check(client, make_user, db, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # byoagent is off at launch; this checks it once it is on
    # Before: an unchecked account approved an MCP draft and a real connect request was sent (PoC F/test_f1_agegate).
    owner, target = make_user("Owner"), make_user("Target")
    _a, t = mk(client, owner, scopes=["connect.draft"])
    res = call(client, t["token"], "draft_connect_request", {"target_user_id": target.id, "message": "hello"})
    appr = res["structuredContent"]["approval_id"]
    _uncheck(db, owner)
    r = client.post(f"/v1/byoagent/approvals/{appr}/approve", headers=auth(owner))
    assert r.status_code == 403 and r.json()["detail"] == AGE_CHECK_DETAIL
    db.expire_all()
    assert db.query(ConnectRequest).filter_by(from_user_id=owner.id).count() == 0
    # ...and the agent token stops working while its owner has no passed age check.
    from agora.modules.byoagent import service as byo

    assert byo.authenticate(db, t["token"]) is None


def test_byoagent_routes_declare_member_tier():
    rs = [r for r in route_tiers.routes() if r.path.startswith("/v1/byoagent/") and r.module.endswith("byoagent.router")]
    weak = [(r.method, r.path) for r in rs if "require_human" in r.deps and "require_member_human" not in r.deps]
    assert not weak, weak


# ---- N5 (b): chat provisioned before the age check ----------------------------------------------------------------
def test_chat_is_provisioned_only_after_the_age_check(client, db, chat):
    from agora.core import events, sideeffects

    u = User(display_name="New", email="new@x.org", status="pending")
    db.add(u)
    db.flush()
    events.publish(db, "user.created", {"user_id": u.id})
    sideeffects.drain(db)
    assert u.zulip_user_id is None and not chat.called("create_user")  # before: created here
    agegate.confirm_age(db, u, date(date.today().year - 30, 1, 1))
    sideeffects.drain(db)
    assert u.zulip_user_id and len(chat.called("create_user")) == 1


def test_refusal_switches_off_a_chat_account_made_by_the_old_flow(db, make_user, chat):
    from agora.core import sideeffects

    kid = make_user("Kid", adult_confirmed=False)  # make_user gives it a chat id, like the old flow did
    with pytest.raises(agegate.AgeCheckError):
        agegate.confirm_age(db, kid, date(date.today().year - 10, 1, 1))
    sideeffects.drain(db)
    assert chat.called("deactivate_user")


# ---- money routes: 18+ tier --------------------------------------------------------------------------------------
def test_every_money_route_is_adult_only():
    flags = route_tiers.money_flags(route_tiers.routes())
    assert not flags, [(r.method, r.path) for r in flags]


# ---- N16: export and instant delete need a fresh sign-in ----------------------------------------------------------
def _stale(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer dev:{user.id}::at={int(time.time()) - 3600}"}


def test_export_needs_a_recent_sign_in(client, make_user):
    u = make_user()
    r = client.post("/v1/account/export", headers=_stale(u))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "reauth_required"  # before: 200, full export
    assert client.post("/v1/account/export", headers=auth(u)).status_code == 200


def test_instant_delete_needs_a_recent_sign_in_but_scheduling_does_not(client, make_user, db):
    u = make_user()
    r = client.delete("/v1/account/me?now=true", headers=_stale(u))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "reauth_required"  # before: erased at once
    db.expire_all()
    assert db.get(User, u.id).status == "active"
    assert client.delete("/v1/account/me", headers=_stale(u)).status_code == 200  # 30-day, cancellable


def test_export_pauses_with_the_exports_kill_switch(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_KILL_SWITCHES", "exports")
    r = client.post("/v1/account/export", headers=auth(make_user()))
    assert r.status_code == 503 and r.json()["detail"] == "paused by operator"
