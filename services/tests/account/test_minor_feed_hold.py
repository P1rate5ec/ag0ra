"""Personas walk on the test server (2026-12-09): a 13-17 member who opened the feed site directly (single sign-on,
never "Connect your feed" in Agora) had an UNLOCKED feed account, and an unconnected adult followed it at once
(following=true, no approval). Agora can only lock an account and set the teen notification policy with the
member's own token, which it gets when the member connects the feed. Until then the account is held (suspended):
the sweep holds it, nothing unsuspends it except the member starting the link in Agora, and the hold is lifted only
for that consent. All against the fake feed engine; the real engine behaviour needs a live walk (personas d7)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from agora.core import sideeffects
from agora.core.ids import utcnow
from agora.modules.account import api, feedlink, lifecycle, remote


@pytest.fixture
def directory(social):
    accounts: list[dict] = []

    def find_accounts(email=None, username=None):
        return [a for a in accounts if (email and a["email"].lower() == email.lower())
                or (username and a["username"].lower() == username.lower())]

    def set_suspended(account_id, value, name):
        social._rec(name, account_id)
        for a in accounts:
            if a["id"] == account_id:
                a["suspended"] = value

    social.find_accounts = find_accounts
    social.list_accounts = lambda staff_only=False: [a for a in accounts if not a["suspended"]
                                                     and (a.get("staff") or not staff_only)]
    social.suspend_account = lambda acct: set_suspended(acct, True, "suspend_account")
    social.unsuspend_account = lambda acct: set_suspended(acct, False, "unsuspend_account")
    return accounts


def _run(db):
    return sideeffects.run_pending(db, due_before=utcnow() + timedelta(days=3650))


def _teen(make_user, **kw):
    return make_user(email=kw.pop("email", "teen@example.org"), mastodon_account_id=kw.pop("mastodon_account_id", None),
                     age_checked=True, adult_confirmed=False, **kw)


@pytest.mark.parametrize("mode", ["suspend", "report", "off"])
def test_sweep_holds_an_unlinked_minor_feed_account_in_every_mode(db, make_user, social, directory, monkeypatch, mode):
    _teen(make_user)
    make_user(email="adult@example.org", mastodon_account_id=None, age_checked=True)
    linked = _teen(make_user, email="linked@example.org", mastodon_account_id="9")
    directory += [{"id": "1", "username": "teen", "email": "Teen@Example.org", "suspended": False},
                  {"id": "2", "username": "adult", "email": "adult@example.org", "suspended": False},
                  {"id": "9", "username": "linked", "email": "linked@example.org", "suspended": False}]
    monkeypatch.setenv("AGORA_FEED_ORPHAN_SWEEP", mode)
    out = api.sweep_feed_orphans(db)
    assert out["minor_holds"] == 1 and out["orphans"] == 0
    assert [c[0][0] for c in social.called("suspend_account")] == ["1"]  # never the adult's or the linked one
    assert linked.mastodon_account_id == "9"


def test_sweep_runs_often_enough_to_matter():
    every = {name: secs for name, _fn, secs in api.PERIODIC_JOBS}
    assert every["account.sweep_feed_orphans"] <= 300


def test_a_held_account_is_not_unsuspended_by_engine_sync(db, make_user, social, directory):
    teen = _teen(make_user)
    directory.append({"id": "1", "username": "teen", "email": "teen@example.org", "suspended": True})
    lifecycle.deactivate(db, teen.id)
    _run(db)
    lifecycle.reactivate(db, teen.id)
    _run(db)
    assert not social.called("unsuspend_account") and directory[0]["suspended"]
    adult = make_user(email="a@example.org", mastodon_account_id=None, age_checked=True)
    directory.append({"id": "2", "username": "a", "email": "a@example.org", "suspended": True})
    remote.sync(db, adult)
    _run(db)
    assert [c[0][0] for c in social.called("unsuspend_account")] == ["2"]  # adults' accounts converge as before


def test_starting_the_link_lifts_the_hold_and_the_sweep_waits_for_the_consent(db, make_user, social, directory,
                                                                              monkeypatch):
    teen = _teen(make_user)
    directory.append({"id": "1", "username": "teen", "email": "teen@example.org", "suspended": True})
    monkeypatch.setattr(social, "authorize_url", lambda state, challenge, redirect: f"https://feed/authorize?s={state}",
                        raising=False)
    out = feedlink.start_link(db, teen.id)
    assert out["authorize_url"].startswith("https://feed/")
    assert [c[0][0] for c in social.called("unsuspend_account")] == ["1"] and not directory[0]["suspended"]
    assert api.sweep_feed_orphans(db)["minor_holds"] == 0  # consent in progress: not suspended under the member
    for row in db.query(feedlink.AccountFeedLink).all():
        row.expires_at = utcnow() - timedelta(minutes=1)
    db.flush()
    assert api.sweep_feed_orphans(db)["minor_holds"] == 1  # abandoned: held again
    assert directory[0]["suspended"]


def test_starting_the_link_leaves_adults_and_linked_minors_alone(db, make_user, social, directory, monkeypatch):
    adult = make_user(email="a@example.org", mastodon_account_id=None, age_checked=True)
    linked = _teen(make_user, email="l@example.org", mastodon_account_id="7")
    directory += [{"id": "2", "username": "a", "email": "a@example.org", "suspended": True},
                  {"id": "7", "username": "l", "email": "l@example.org", "suspended": False}]
    monkeypatch.setattr(social, "authorize_url", lambda *a: "https://feed/authorize", raising=False)
    feedlink.start_link(db, adult.id)
    feedlink.start_link(db, linked.id)
    assert not social.called("unsuspend_account")

