from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core.groups import create_group
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.modules.secondopinion import api, service
from agora.modules.secondopinion.models import Escalation, Expert

Q = "Why does my CRISPR knockout in HEK293 cells show no phenotype after puromycin selection?"


def _expert(db, user, fields=("CRISPR genome editing",), price=0, **kw):
    ex = Expert(user_id=user.id, fields=list(fields), price_minor=price,
                evidence={"n_works": 4, "fields": {fields[0]: {"n": 4, "titles": ["CRISPR knockout screens in HEK293"]}}}, **kw)
    db.add(ex)
    db.flush()
    return ex


def _notified(db, user_id):
    """The persisted event_log copy is minimized (user_id, kind only), so read the delivered inbox item for the
    title/body the recipient actually sees."""
    from agora.modules.notifications.models import NotificationItem

    events = [e.payload for e in db.query(EventLog).filter(EventLog.type == "notify").all() if e.payload["user_id"] == user_id]
    assert all(set(p) <= {"user_id", "kind"} for p in events)  # no notification text kept in the event log
    items = db.query(NotificationItem).filter(NotificationItem.user_id == user_id).order_by(NotificationItem.created_at).all()
    return [{"kind": i.kind, "title": i.title, "body": i.body} for i in items]


def test_team_ladder_free_flow(db, make_user):
    alice, bob, carol = make_user("Alice"), make_user("Bob"), make_user("Carol")
    g = create_group(db, "Lab", alice.id, [bob.id, carol.id])
    esc = api.escalate(db, alice.id, Q, "group", g.id, group_id=g.id)
    assert esc["state"] == "team" and esc["candidates_asked"] == 2
    note = _notified(db, bob.id)[-1]
    assert note["kind"] == "secondopinion.request" and "HEK293 cells show" not in note["body"]  # confidential teaser
    with pytest.raises(HTTPException):
        api.claim(db, esc["id"], bob.id)  # must agree to confidentiality
    view = api.claim(db, esc["id"], bob.id, agree_confidentiality=True)
    assert view["question"] == Q
    with pytest.raises(HTTPException):
        api.claim(db, esc["id"], carol.id, agree_confidentiality=True)
    with pytest.raises(HTTPException):
        api.answer(db, esc["id"], carol.id, "nope")
    st = api.answer(db, esc["id"], bob.id, "Check the guide efficiency with a T7E1 assay.", confidence=0.7, references=["doi:10/x"])
    a = st["answer"]
    assert a["kind"] == "human_expert_input" and a["trusted_for_prompt"] is False and a["text"].startswith("Check")
    assert a["responder"]["user_id"] == bob.id and a["confidence"] == 0.7
    with pytest.raises(HTTPException):
        api.accept(db, esc["id"], carol.id, True)
    st = api.accept(db, esc["id"], alice.id, True)
    assert st["state"] == "accepted" and st["payment_state"] == "none"


def test_team_timeout_moves_to_experts_with_evidence_and_conflicts(db, make_user):
    alice, bob, ex1, ex2, ex3 = (make_user(n) for n in ("Alice", "Bob", "Ex1", "Ex2", "Ex3"))
    create_group(db, "Lab", alice.id, [bob.id])
    _expert(db, ex1)
    _expert(db, ex2, institution="Rival U")
    _expert(db, ex3, price=5000)  # priced above max -> not asked
    esc = service.escalate(db, alice.id, Q, "agent", None, exclude_institutions=["rival u"])
    assert esc.state == "team"
    service.advance(db, esc, utcnow() + timedelta(minutes=31))
    assert esc.state == "experts"
    st = api.status(db, esc.id)
    assert st["candidates_asked"] == 2  # bob + ex1
    api.claim(db, esc.id, ex1.id, agree_confidentiality=True)
    st = api.answer(db, esc.id, ex1.id, "Use a second guide.")
    creds = st["answer"]["responder"]
    assert creds["is_registered_expert"] and creds["evidence"]["relevant_works"] == 4
    assert creds["evidence"]["titles"] == ["CRISPR knockout screens in HEK293"]


def test_no_teammates_no_experts_expires(db, make_user):
    alice = make_user("Alice")
    st = api.escalate(db, alice.id, Q, "other", None)
    assert st["state"] == "expired"


def test_blocked_users_are_skipped(db, make_user, monkeypatch):
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1)
    from agora.modules.moderation import api as mod

    monkeypatch.setattr(mod, "blocked_ids", lambda db, uid: {ex1.id})
    assert api.escalate(db, alice.id, Q, "other", None)["state"] == "expired"


def test_paid_flag_off_forces_free(db, make_user):
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1, price=2000)
    st = api.escalate(db, alice.id, Q, "other", None, max_price_minor=5000)
    assert st["max_price_minor"] == 0 and st["state"] == "expired"


def test_paid_human_creates_escrow_deal_and_withholds_until_funded(db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_SECONDOPINION_PAID", "1")
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1, price=2000)
    st = api.escalate(db, alice.id, Q, "other", None, max_price_minor=5000)
    assert st["state"] == "experts"
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    st = api.status(db, st["id"])
    assert st["price_minor"] == 2000 and st["payment_state"] == "deal_created"
    assert st["payment"]["deal"]["state"] == "draft" and st["payment"]["deal"]["total_minor"] == 2000
    st = api.answer(db, st["id"], ex1.id, "secret answer")
    assert st["answer"]["text"] is None and st["answer"]["withheld"]
    from agora.modules.secondopinion import payment

    monkeypatch.setattr(payment, "is_funded", lambda db, deal_id: True)
    assert api.status(db, st["id"])["answer"]["text"] == "secret answer"
    st = api.accept(db, st["id"], alice.id, True)
    assert st["payment_state"] == "release_requested" and "/approve" in st["payment"]["release"]


def test_agent_without_passport_needs_human_approval(db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_SECONDOPINION_PAID", "1")
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    bot = make_user("Bot", is_agent=True, owner_user_id=alice.id)
    other = make_user("Other")
    _expert(db, ex1, price=1000)
    with pytest.raises(HTTPException):
        api.escalate(db, other.id, Q, "agent", None, agent_id=bot.id, max_price_minor=1000)
    st = api.escalate(db, alice.id, Q, "agent", None, agent_id=bot.id, max_price_minor=1000)
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    assert api.status(db, st["id"])["payment_state"] == "needs_human_approval"
    esc = service.approve_spend(db, st["id"], alice.id)
    assert esc.payment_state == "deal_created" and esc.deal_id


def test_agent_passport_authorizes(db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_SECONDOPINION_PAID", "1")
    from agora.modules.secondopinion import payment

    monkeypatch.setattr(payment, "authorize_agent_spend", lambda db, esc: True)
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    bot = make_user("Bot", is_agent=True, owner_user_id=alice.id)
    _expert(db, ex1, price=1000)
    st = api.escalate(db, alice.id, Q, "agent", None, agent_id=bot.id, max_price_minor=1000)
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    assert api.status(db, st["id"])["payment_state"] == "deal_created"


def test_no_show_and_auto_accept(db, make_user):
    alice, ex1, ex2 = make_user("Alice"), make_user("Ex1"), make_user("Ex2")
    _expert(db, ex1)
    st = api.escalate(db, alice.id, Q, "other", None)
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    _expert(db, ex2)
    esc = db.get(Escalation, st["id"])
    service.advance(db, esc, utcnow() + timedelta(minutes=121))
    assert esc.state == "experts" and esc.claimed_by is None
    api.claim(db, esc.id, ex2.id, agree_confidentiality=True)
    api.answer(db, esc.id, ex2.id, "answer")
    assert api.advance_due(db, utcnow() + timedelta(hours=73)) == 1
    assert esc.state == "accepted" and esc.accepted_by == "auto"
    ex = db.query(Expert).filter_by(user_id=ex2.id).one()
    assert ex.accepted_count == 1 and ex.answers_count == 1


def test_helpful_gives_assist_when_available(db, make_user, monkeypatch):
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1)
    st = api.escalate(db, alice.id, Q, "other", None)
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    api.answer(db, st["id"], ex1.id, "answer")
    res = api.mark_helpful(db, st["id"], alice.id, True)  # real assists module
    assert res["helpful"] is True and res["assist_id"]
    from agora.modules.assists import api as assists

    assert assists.verify(db, res["assist_id"])


def test_export_and_delete(db, make_user):
    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1)
    st = api.escalate(db, alice.id, Q, "other", None)
    assert api.export_user_data(db, alice.id)["escalations"][0]["question"] == Q
    assert api.export_user_data(db, ex1.id)["expert_profile"]["fields"]
    from agora.core import events

    events.publish(db, "user.deleted", {"user_id": alice.id})
    esc = db.get(Escalation, st["id"])
    assert esc.question == "[deleted]" and esc.state == "cancelled"
    events.publish(db, "user.deleted", {"user_id": ex1.id})
    assert db.query(Expert).count() == 0


def test_paid_end_to_end_with_real_escrow(db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_SECONDOPINION_PAID", "1")
    from agora.modules.escrow import api as escrow

    alice, ex1 = make_user("Alice"), make_user("Ex1")
    _expert(db, ex1, price=3000)
    st = api.escalate(db, alice.id, Q, "other", None, max_price_minor=3000)
    api.claim(db, st["id"], ex1.id, agree_confidentiality=True)
    deal_id = api.status(db, st["id"])["payment"]["deal"]["deal_id"]
    escrow.propose(db, deal_id, alice.id)
    escrow.sign(db, deal_id, alice.id)
    escrow.sign(db, deal_id, ex1.id)
    escrow.mark_funded(db, deal_id)
    st = api.answer(db, st["id"], ex1.id, "paid answer")
    assert st["answer"]["text"] == "paid answer"
    assert escrow.deal_status(db, deal_id)["milestones"][0]["state"] == "delivered"
    st = api.accept(db, st["id"], alice.id, True)
    assert st["payment_state"] == "released"
    from agora.core import sideeffects

    sideeffects.drain(db)  # provider payout runs after commit (audit C2)
    assert escrow.deal_status(db, deal_id)["milestones"][0]["state"] in ("released", "settled", "paid")
