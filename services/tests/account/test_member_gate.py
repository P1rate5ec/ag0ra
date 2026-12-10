"""Third-pass N1 and N8 (Agora is the only front door to the engines): the Keycloak role `agora-member` follows the
account's eligibility; bans and erasure reach feed accounts the member never linked; younger members' feed accounts
are locked; the orphan sweep suspends feed accounts without an eligible member. All against fakes (no Keycloak, no
feed engine): what the real engines do is covered by the realm/edge config tests and is UNVERIFIED live."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.ids import utcnow
from agora.modules.account import agegate, api, erasure, lifecycle, membership, service
from agora.modules.security import keycloak

ROLE = membership.MEMBER_ROLE


@pytest.fixture
def kc():
    fake = keycloak.FakeKeycloakAdmin(seed=False)
    keycloak.set_admin(fake)
    yield fake
    keycloak.set_admin(None)


@pytest.fixture
def feed_accounts(social):
    """Give the fake feed engine an account directory with the optional lookups the real bridge has."""
    accounts: list[dict] = []
    removed: list[tuple[str, str]] = []
    followers: dict[str, list[str]] = {}

    def find_accounts(email=None, username=None):
        return [a for a in accounts if (email and a["email"].lower() == email.lower())
                or (username and a["username"].lower() == username.lower())]

    def list_accounts(staff_only=False):
        return [a for a in accounts if not a["suspended"] and (a.get("staff") or not staff_only)]

    def suspend(account_id):
        social._rec("suspend_account", account_id)
        for a in accounts:
            if a["id"] == account_id:
                a["suspended"] = True

    social.find_accounts = find_accounts
    social.list_accounts = list_accounts
    social.suspend_account = suspend
    social.followers = lambda acct: list(followers.get(acct, []))
    social.remove_from_followers = lambda acct, f: removed.append((acct, f))
    return {"accounts": accounts, "removed": removed, "followers": followers}


def _run(db):
    return sideeffects.run_pending(db, due_before=utcnow() + timedelta(days=3650))


# ---- sign-in role -------------------------------------------------------------------------------------------------
def test_age_check_grants_the_role_and_a_refusal_never_does(db, make_user, kc):
    teen = make_user(keycloak_sub="kc-teen", status="pending", adult_confirmed=False)
    child = make_user(keycloak_sub="kc-child", status="pending", adult_confirmed=False)
    today = utcnow().date()
    agegate.confirm_age(db, teen, date(today.year - 15, 1, 1))
    with pytest.raises(agegate.AgeCheckError):
        agegate.confirm_age(db, child, date(today.year - 10, 1, 1))
    _run(db)
    assert kc.has_realm_role("kc-teen", ROLE)
    assert not kc.has_realm_role("kc-child", ROLE)  # refused under-13: no engine sign-in


def test_pending_user_never_gets_the_role(db, make_user, kc):
    u = make_user(keycloak_sub="kc-p", status="pending", adult_confirmed=False)
    membership.sync_role(db, u.id)
    _run(db)
    assert not kc.has_realm_role("kc-p", ROLE)


def test_ban_revokes_and_signs_out_unban_restores(db, make_user, kc):
    u = make_user(keycloak_sub="kc-b", age_checked=True)
    kc.sessions["kc-b"] = [{"id": "s1"}]
    membership.sync_role(db, u.id)
    _run(db)
    assert kc.has_realm_role("kc-b", ROLE)
    service.ban(db, u.id, "spam", None)
    _run(db)
    assert not kc.has_realm_role("kc-b", ROLE) and kc.sessions["kc-b"] == []
    service.unban(db, u.id, None)
    _run(db)
    assert kc.has_realm_role("kc-b", ROLE)


def test_deactivation_and_age_reset_revoke(db, make_user, kc):
    u = make_user(keycloak_sub="kc-d", age_checked=True)
    membership.sync_role(db, u.id)
    _run(db)
    lifecycle.deactivate(db, u.id)
    _run(db)
    assert not kc.has_realm_role("kc-d", ROLE)
    lifecycle.reactivate(db, u.id)
    _run(db)
    assert kc.has_realm_role("kc-d", ROLE)
    agegate.staff_reset(db, u)
    _run(db)
    assert not kc.has_realm_role("kc-d", ROLE)


def test_keycloak_failure_is_retried_and_the_reconcile_job_backfills(db, make_user, kc, monkeypatch):
    existing = make_user(keycloak_sub="kc-old", age_checked=True)  # member from before the role existed
    assert api.reconcile_member_roles(db) == {"backfilled": 1, "requeued": 0}
    monkeypatch.setattr(kc, "set_realm_role", lambda *a: (_ for _ in ()).throw(keycloak.KeycloakUnavailable("down")))
    for _ in range(sideeffects.MAX_ATTEMPTS):
        _run(db)
    assert not kc.has_realm_role("kc-old", ROLE)
    monkeypatch.undo()
    assert api.reconcile_member_roles(db) == {"backfilled": 0, "requeued": 1}
    _run(db)
    assert kc.has_realm_role(existing.keycloak_sub, ROLE)
    assert api.reconcile_member_roles(db) == {"backfilled": 0, "requeued": 0}


# ---- unlinked feed accounts ---------------------------------------------------------------------------------------
def test_ban_suspends_an_unlinked_feed_account_by_exact_email(db, make_user, kc, social, feed_accounts):
    u = make_user(email="Ann@Example.org", mastodon_account_id=None, age_checked=True)
    feed_accounts["accounts"] += [{"id": "m-ann", "username": "ann", "email": "ann@example.org", "suspended": False},
                                  {"id": "m-ann2", "username": "ann2", "email": "ann@example.org.evil", "suspended": False}]
    service.ban(db, u.id, "", None)
    _run(db)
    assert [c[0][0] for c in social.called("suspend_account")] == ["m-ann"]  # before the fix: nothing suspended
    service.unban(db, u.id, None)
    _run(db)
    assert [c[0][0] for c in social.called("unsuspend_account")] == ["m-ann"]


def test_erasure_deletes_an_unlinked_feed_account_and_keeps_the_email_sealed(db, make_user, kc, social, feed_accounts):
    u = make_user(email="gone@example.org", mastodon_account_id=None, keycloak_sub="kc-g")
    feed_accounts["accounts"].append({"id": "m-gone", "username": "gone", "email": "gone@example.org", "suspended": False})
    er = erasure.start(db, u.id)
    rows = db.scalars(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == erasure.NETWORK_KIND)).all()
    feed = next(r for r in rows if r.payload["step"] == "feed.delete")
    assert feed.payload["target"] == erasure.FEED_LOOKUP and "gone@example.org" not in str(feed.payload)
    sideeffects.drain(db)
    assert [c[0][0] for c in social.called("delete_account")] == ["m-gone"]  # before the fix: "nothing to delete"
    db.refresh(er)
    assert er.status == "complete"


def test_erasure_without_any_feed_account_completes(db, make_user, kc, social, feed_accounts):
    u = make_user(email="none@example.org", mastodon_account_id=None, keycloak_sub="kc-n")
    er = erasure.start(db, u.id)
    sideeffects.drain(db)
    db.refresh(er)
    assert er.status == "complete" and not social.called("delete_account")


# ---- younger members' feed accounts (N8) --------------------------------------------------------------------------
def test_minor_feed_is_locked_and_stranger_followers_removed(db, make_user, social, feed_accounts):
    kid = make_user(age_checked=True, adult_confirmed=False)
    stranger = make_user(age_checked=True)
    peer = make_user(age_checked=True, adult_confirmed=False)
    feed_accounts["followers"][kid.mastodon_account_id] = [stranger.mastodon_account_id, peer.mastodon_account_id, "m-unknown"]
    membership.sync_feed_privacy(db, kid.id)
    _run(db)
    assert ((kid.mastodon_account_id, {"locked": True, "discoverable": False}), {}) in social.called("update_profile")
    assert sorted(f for _, f in feed_accounts["removed"]) == sorted([stranger.mastodon_account_id, "m-unknown"])


def test_adult_feed_settings_are_left_alone(db, make_user, social, feed_accounts):
    adult = make_user(age_checked=True)
    membership.sync_feed_privacy(db, adult.id)
    _run(db)
    assert not social.called("update_profile")


def test_linking_and_the_daily_job_apply_the_minor_settings(db, make_user, social, feed_accounts):
    from agora.core import events

    kid = make_user(age_checked=True, adult_confirmed=False)
    events.publish(db, "account.feed_linked", {"user_id": kid.id, "account_id": kid.mastodon_account_id})
    _run(db)
    assert len(social.called("update_profile")) == 1
    assert api.reconcile_feed_privacy(db) == {"queued": 1}
    _run(db)
    assert len(social.called("update_profile")) == 2


# ---- orphan sweep -------------------------------------------------------------------------------------------------
def test_orphan_sweep_suspends_only_accounts_without_an_eligible_member(db, make_user, social, feed_accounts, monkeypatch):
    member = make_user(email="m@example.org", mastodon_account_id=None, age_checked=True)
    make_user(email="p@example.org", mastodon_account_id=None, status="pending", adult_confirmed=False)
    acc = feed_accounts["accounts"]
    acc += [{"id": "1", "username": "m", "email": "M@example.org", "suspended": False},
            {"id": "2", "username": "p", "email": "p@example.org", "suspended": False},       # refused / unfinished
            {"id": "3", "username": "x", "email": "x@example.org", "suspended": False},       # self-registered only
            {"id": "4", "username": "owner", "email": "o@example.org", "suspended": False, "staff": True},
            {"id": "5", "username": "bridge", "email": "b@example.org", "suspended": False}]
    monkeypatch.setenv("AGORA_FEED_SWEEP_KEEP", "bridge")
    monkeypatch.setenv("AGORA_FEED_ORPHAN_SWEEP", "report")
    assert api.sweep_feed_orphans(db) == {"mode": "report", "orphans": 2, "suspended": 0, "minor_holds": 0}
    monkeypatch.setenv("AGORA_FEED_ORPHAN_SWEEP", "suspend")
    assert api.sweep_feed_orphans(db) == {"mode": "suspend", "orphans": 2, "suspended": 2, "minor_holds": 0}
    assert sorted(c[0][0] for c in social.called("suspend_account")) == ["2", "3"]
    assert member.status == "active"


def test_orphan_sweep_is_a_no_op_without_engine_support(db, social):
    assert api.sweep_feed_orphans(db)["mode"] == "unsupported"


def test_minor_feed_gets_the_teen_notification_policy_and_the_daily_job_reapplies_it(db, make_user, social,
                                                                                      feed_accounts):
    """Review safety #1: follows were gated but anyone could DM (direct visibility) or @mention a 13-17 member.
    The engine's notification policy now drops private mentions and everyone the teen does not follow; re-applied daily."""
    kid = make_user(age_checked=True, adult_confirmed=False)
    adult = make_user(age_checked=True)
    membership.sync_feed_privacy(db, kid.id)
    membership.sync_feed_privacy(db, adult.id)
    _run(db)
    assert social.notification_policies == {kid.mastodon_account_id: membership.TEEN_NOTIFICATION_POLICY}
    assert membership.TEEN_NOTIFICATION_POLICY["for_private_mentions"] == "drop"
    # Personas walk on the test server (2026-12-09): with "filter", an unconnected adult's @mention waited in the
    # teen's filtered notifications, one tap away. Everyone the teen does not follow is dropped; the teen's follows
    # are their own choice (and their followers pass the teen rule).
    assert membership.TEEN_NOTIFICATION_POLICY["for_not_following"] == "drop"
    assert {membership.TEEN_NOTIFICATION_POLICY[k] for k in ("for_not_followers", "for_new_accounts")} == {"filter"}
    assert "accept" not in membership.TEEN_NOTIFICATION_POLICY.values()
    social.notification_policies[kid.mastodon_account_id]["for_private_mentions"] = "accept"  # member changed it
    assert api.reconcile_feed_privacy(db) == {"queued": 1}
    _run(db)
    assert social.notification_policies[kid.mastodon_account_id]["for_private_mentions"] == "drop"
    assert len(social.called("set_notification_policy")) == 2


def test_policy_failure_is_retried_after_the_lock_and_follower_cleanup(db, make_user, social, feed_accounts,
                                                                       monkeypatch):
    """Failure injection: an engine refusing the policy (e.g. older than 4.3) still gets the lock and the clean-up,
    and the outbox row stays retryable instead of reporting success."""
    kid = make_user(age_checked=True, adult_confirmed=False)
    stranger = make_user(age_checked=True)
    feed_accounts["followers"][kid.mastodon_account_id] = [stranger.mastodon_account_id]

    def refuse(acct, policy):
        raise RuntimeError("404 from engine")

    monkeypatch.setattr(social, "set_notification_policy", refuse, raising=False)
    membership.sync_feed_privacy(db, kid.id)
    _run(db)
    assert social.called("update_profile") and feed_accounts["removed"]
    row = db.scalars(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == membership.FEED_PRIVACY_KIND)).one()
    assert row.status != "done"
