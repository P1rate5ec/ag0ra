from datetime import timedelta

from sqlalchemy import select

from agora.core import events
from agora.modules.reputation import api, rules, service
from agora.modules.reputation.models import ReputationCredit


def test_thresholds_match_spec_formula():
    t = rules.thresholds()
    assert t == [int(5 * round(15 * (n - 1) ** 2.3 / 5)) for n in range(1, 26)]
    assert rules.name_of(1) == ("Scholar", "Rama") and rules.name_of(25) == ("Bombadil", "Parallax")
    assert rules.name_of(14) == ("Psychohistorian", "Axiom")
    assert rules.step_for(0) == 1 and rules.step_for(14) == 1 and rules.step_for(15) == 2 and rules.step_for(10**6) == 25


def test_rank_shape_and_progress(db, make_user):
    u, h = make_user(), make_user()
    service.credit(db, u.id, 10, "test", "a", from_user_id=h.id)
    r = api.rank(db, u.id)
    assert r["name"] == "Scholar · Rama" and r["radiants"] == 10 and r["next_at"] == 15 and r["parsecs"] == 0
    assert r["next_name"] == "Scholar · Delta-V" and 0 < r["progress"] < 1


def test_assist_accepted_credits_receiver_with_weight(db, make_user):
    giver, helper = make_user(), make_user()
    events.publish(db, "assists.accepted", {"assist_id": "as1", "giver_id": giver.id, "receiver_id": helper.id,
                                            "weight": 0.5})
    assert api.radiants(db, helper.id) == 5 and api.radiants(db, giver.id) == 0
    # same event again: idempotent
    events.publish(db, "assists.accepted", {"assist_id": "as1", "giver_id": giver.id, "receiver_id": helper.id,
                                            "weight": 0.5})
    assert api.radiants(db, helper.id) == 5


def test_assist_end_to_end_through_assists_module(db, make_user):
    from agora.modules.assists import api as assists_api
    from agora.modules.assists import service as assists_service

    giver, helper = make_user(), make_user()
    text = "Reviewed my mixed-effects model and found the missing random slope; that unblocked the whole revision."
    a = assists_api.give(db, giver.id, helper.id, text)
    assert api.radiants(db, helper.id) == 0  # nothing until accepted
    assists_service.respond(db, a["id"], helper.id, accept=True)
    assert api.radiants(db, helper.id) == 10


def test_interview_good_fit_and_retraction(db, make_user):
    a, b = make_user(), make_user()
    events.publish(db, "interview.rated", {"rater_id": a.id, "other_id": b.id, "good_fit": True})
    assert api.radiants(db, b.id) == 5
    events.publish(db, "interview.rated", {"rater_id": a.id, "other_id": b.id, "good_fit": False})
    assert api.radiants(db, b.id) == 0
    rows = db.execute(select(ReputationCredit).where(ReputationCredit.user_id == b.id)).scalars().all()
    assert sorted(r.amount for r in rows) == [-5, 5]  # append-only: the reversal is a new row
    events.publish(db, "interview.rated", {"rater_id": a.id, "other_id": b.id, "good_fit": True})
    assert api.radiants(db, b.id) == 5


def test_request_accepted_credits_both_and_other_rules(db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    events.publish(db, "request.accepted", {"request_id": "r1", "from_user_id": a.id, "to_user_id": b.id})
    assert api.radiants(db, a.id) == 2 and api.radiants(db, b.id) == 2
    events.publish(db, "missingpiece.resolved", {"request_id": "m1", "author_id": a.id, "helper_id": c.id})
    events.publish(db, "outsidetesters.finding_accepted", {"programme_id": "p", "finding_id": "f1", "tester_id": c.id})
    assert api.radiants(db, c.id) == 20


def test_ledger_confirm_then_dispute_reverses(db, make_user):
    a, b = make_user(), make_user()
    events.publish(db, "ledger.contribution_confirmed", {"contribution_id": "c1", "user_id": a.id, "by": b.id,
                                                         "group_id": None})
    assert api.radiants(db, a.id) == 8
    events.publish(db, "ledger.contribution_disputed", {"contribution_id": "c1", "group_id": "g", "by": b.id})
    assert api.radiants(db, a.id) == 0
    # logging alone earns nothing (credit only once confirmed by the other party)
    events.publish(db, "ledger.contribution_logged", {"contribution_id": "c2", "user_id": a.id, "group_id": "g"})
    assert api.radiants(db, a.id) == 0


def test_agents_never_earn_or_confirm(db, make_user):
    human = make_user()
    agent = make_user(is_agent=True, owner_user_id=human.id)
    events.publish(db, "missingpiece.resolved", {"request_id": "m1", "author_id": human.id, "helper_id": agent.id})
    assert api.radiants(db, agent.id) == 0
    events.publish(db, "missingpiece.resolved", {"request_id": "m2", "author_id": agent.id, "helper_id": human.id})
    assert api.radiants(db, human.id) == 0


def test_blocked_pair_earns_nothing(db, make_user, monkeypatch):
    from agora.modules.moderation import api as mod

    a, b = make_user(), make_user()
    monkeypatch.setattr(mod, "is_blocked", lambda d, x, y: True)
    events.publish(db, "missingpiece.resolved", {"request_id": "m1", "author_id": a.id, "helper_id": b.id})
    assert api.radiants(db, b.id) == 0


def test_banned_member_is_frozen(db, make_user):
    a, b = make_user(), make_user(status="banned")
    events.publish(db, "missingpiece.resolved", {"request_id": "m1", "author_id": a.id, "helper_id": b.id})
    assert api.radiants(db, b.id) == 0


def test_pair_cap_and_daily_cap(db, make_user):
    helper, friend = make_user(), make_user()
    for i in range(8):  # 8 x 10 = 80 from one person, capped at 50 per 30 days
        service.credit(db, helper.id, 10, "test", f"p{i}", from_user_id=friend.id)
    assert api.radiants(db, helper.id) == 50
    rows = db.execute(select(ReputationCredit).where(ReputationCredit.user_id == helper.id)).scalars().all()
    assert sum(r.requested for r in rows) == 80  # what the cap dropped stays visible to moderators
    for _ in range(20):
        service.credit(db, helper.id, 10, "test", f"d{_}", from_user_id=make_user().id)
    assert api.radiants(db, helper.id) == 150  # at most 150 per day


def test_pair_window_expires(db, make_user):
    helper, friend = make_user(), make_user()
    service.credit(db, helper.id, 50, "test", "old", from_user_id=friend.id)
    old = db.execute(select(ReputationCredit)).scalar_one()
    old.created_at = old.created_at - timedelta(days=31)
    db.flush()
    service.credit(db, helper.id, 10, "test", "new", from_user_id=friend.id)
    assert api.radiants(db, helper.id) == 60


def test_rank_up_publishes_once_and_notifies(db, make_user, monkeypatch):
    seen: list[tuple[str, dict]] = []
    real = events.publish
    monkeypatch.setattr(events, "publish", lambda d, t, p=None: (seen.append((t, p or {})), real(d, t, p)))
    u = make_user()
    c = service.credit(db, u.id, 20, "test", "a", from_user_id=make_user().id)
    assert [p["step"] for t, p in seen if t == "reputation.rank_changed"] == [2]
    assert any(t == "notify" and p["kind"] == "reputation.rank_up" for t, p in seen)
    service.reverse(db, c.id, "test")
    service.credit(db, u.id, 20, "test", "b", from_user_id=make_user().id)
    assert len([t for t, _ in seen if t == "reputation.rank_changed"]) == 1


def test_bombadil_nod_flag(db, make_user, monkeypatch):
    u = make_user()
    service.credit(db, u.id, 15000, "manual", "x", capped=False)
    assert api.rank(db, u.id)["tier"] == "Bombadil"
    data = dict(rules.rules()) | {"bombadil_requires_nod": True}
    monkeypatch.setattr(rules, "rules", lambda: data)
    assert api.rank(db, u.id)["name"] == "First Speaker · Parallax"
    service.settings_row(db, u.id, create=True).bombadil_nod = True
    assert api.rank(db, u.id)["tier"] == "Bombadil"


def test_unlocks_use_last_12_months(db, make_user):
    u = make_user()
    c = service.credit(db, u.id, 3000, "manual", "x", capped=False)
    assert "host_open_groups" in api.unlocks(db, u.id) and "more_connect_requests" in api.unlocks(db, u.id)
    c.created_at = c.created_at - timedelta(days=400)
    db.flush()
    assert api.unlocks(db, u.id) == [] and api.rank(db, u.id)["tier"] == "Psychohistorian"  # rank never drops


def test_no_payment_events_are_subscribed():
    for e in rules.subscribed_events():
        assert not e.startswith(("payments.", "escrow.", "lookthenpay.", "business.", "ideamarket."))


def test_user_deleted_removes_rows(db, make_user):
    a, b = make_user(), make_user()
    service.credit(db, a.id, 10, "test", "x", from_user_id=b.id)
    service.credit(db, b.id, 10, "test", "y", from_user_id=a.id)
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert api.radiants(db, a.id) == 0
    row = db.execute(select(ReputationCredit).where(ReputationCredit.user_id == b.id)).scalar_one()
    assert row.from_user_id is None and api.radiants(db, b.id) == 10


def test_chronons_count_months(db, make_user):
    u, h = make_user(), make_user()
    c1 = service.credit(db, u.id, 5, "test", "1", from_user_id=h.id)
    service.credit(db, u.id, 5, "test", "2", from_user_id=h.id)
    c1.created_at = c1.created_at - timedelta(days=70)
    db.flush()
    assert service.chronons(db, u.id) == 2


def test_no_payment_code_touches_reputation():
    from pathlib import Path

    mods = Path(__file__).resolve().parents[2] / "agora" / "modules"
    for name in ("payments", "escrow", "lookthenpay"):
        for f in (mods / name).rglob("*.py"):
            assert "reputation" not in f.read_text(), f
