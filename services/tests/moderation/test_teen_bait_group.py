"""Review safety #4: two adult accounts could manufacture reach to a 13-17 member. A creates a bait group, B joins
first, the teen asks to join and A approves; 72 hours later B could send the teen connect requests and DMs. The old
helper `chosen_group` encoded exactly that shape (host added the adult, then approved the teen)."""
from __future__ import annotations

from datetime import timedelta

from agora.core import groups as core
from agora.modules.groups import api as gapi
from agora.modules.moderation import api as mod
from agora.modules.moderation import teen as teen_rule
from tests.moderation.teen_helpers import bait_group, chosen_group


def _teen(make_user):
    return make_user("Teen", age_checked=True, adult_confirmed=False)


def _connect(db, a, b):
    from agora.modules.requests.models import Connection

    x, y = sorted((a.id, b.id))
    db.add(Connection(user_a=x, user_b=y))
    db.commit()


def test_bait_group_does_not_give_the_accomplice_reach(db, make_user):
    a, b, kid = make_user("A"), make_user("B"), _teen(make_user)
    bait_group(db, a, b, kid)
    assert not mod.teen_pair_allowed(db, b.id, kid.id)  # before the fix: True
    assert not mod.teen_pair_allowed(db, a.id, kid.id)


def test_old_helper_shape_no_longer_counts(db, make_user):
    """Host added the adult directly, then approved the teen: the host is a gatekeeper who let the adult in."""
    host, adult, kid = make_user("Host"), make_user("Adult"), _teen(make_user)
    g = core.create_group(db, "Lab", host.id, [adult.id])
    gapi.record_origin(db, g.id, host.id, "created", host.id, True)
    gapi.record_origin(db, g.id, adult.id, "direct", host.id, False)
    m = core.add_member(db, g.id, kid.id)
    gapi.record_origin(db, g.id, kid.id, "join_request", host.id, True)
    m.joined_at -= timedelta(days=10)
    core.membership(db, g.id, adult.id).joined_at = m.joined_at - timedelta(days=30)
    db.commit()
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_group_admin_never_counts_by_tenure(db, make_user):
    adult, kid = make_user("Adult"), _teen(make_user)
    g = chosen_group(db, make_user, adult, kid)
    assert mod.teen_pair_allowed(db, adult.id, kid.id)
    core.membership(db, g.id, adult.id).role = "admin"
    db.commit()
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_adult_connected_to_a_gatekeeper_does_not_count(db, make_user):
    adult, kid = make_user("Adult"), _teen(make_user)
    g = chosen_group(db, make_user, adult, kid)
    assert mod.teen_pair_allowed(db, adult.id, kid.id)
    _connect(db, adult, db.get(type(adult), g.created_by))
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)


def test_adult_must_have_been_there_two_weeks_before_the_teen(db, make_user):
    adult, kid = make_user("Adult"), _teen(make_user)
    chosen_group(db, make_user, adult, kid, adult_days_before=13)
    assert not mod.teen_pair_allowed(db, adult.id, kid.id)
    assert teen_rule.adult_prior() == timedelta(days=14)


def test_the_safe_tenure_path_and_the_teens_own_choice_still_work(db, make_user):
    adult, kid = make_user("Adult"), _teen(make_user)
    chosen_group(db, make_user, adult, kid)
    assert mod.teen_pair_allowed(db, adult.id, kid.id)


def test_requests_module_failure_fails_closed(db, make_user, monkeypatch):
    adult, kid = make_user("Adult"), _teen(make_user)
    chosen_group(db, make_user, adult, kid)
    import agora.modules.requests.api as rapi

    def boom(*a, **k):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(rapi, "are_connected", boom)
    assert not teen_rule.chosen_shared_group(db, adult.id, kid.id)
