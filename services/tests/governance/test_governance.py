from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from agora.core import groups
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.modules.governance import api, disputes, service
from tests.conftest import auth


@pytest.fixture
def team(db, make_user):
    us = [make_user(n) for n in ("A", "B", "C", "D")]
    g = groups.create_group(db, "Lab", us[0].id, [u.id for u in us[1:]], ai_policy="read")
    db.commit()
    return us, g


def _events(db, t):
    return [e.payload for e in db.execute(select(EventLog).where(EventLog.type == t)).scalars()]


def test_vote_passes_and_runs_handler(db, team):
    us, g = team
    seen = []
    api.register_action("test_action", lambda db, p: seen.append(p["payload"]) or {"ok": 1})
    p = api.propose(db, g.id, us[0].id, "test_action", {"x": 1}, "Do it")
    for u in us[:3]:
        service.cast_vote(db, p["id"], u.id, "yes")
    with pytest.raises(HTTPException):
        service.cast_vote(db, p["id"], us[0].id, "yes")
    assert api.vote_result(db, p["id"])["status"] == "open"
    service.cast_vote(db, p["id"], us[3].id, "no")  # all voted -> closes early
    r = api.vote_result(db, p["id"])
    assert r["passed"] and seen == [{"x": 1}]
    assert _events(db, "governance.vote_closed")[0]["passed"] is True


def test_quorum_threshold_deadline(db, team):
    us, g = team
    service.create_charter(db, g.id, us[0].id, "standard", {"threshold": "two_thirds", "quorum": 0.75})
    p = api.propose(db, g.id, us[0].id, "custom", {}, "t")
    service.cast_vote(db, p["id"], us[0].id, "yes")
    service.cast_vote(db, p["id"], us[1].id, "yes")
    assert api.close_due_votes(db, utcnow()) == []
    assert api.close_due_votes(db, utcnow() + timedelta(days=30)) == [p["id"]]
    assert api.vote_result(db, p["id"])["status"] == "no_quorum"
    p2 = api.propose(db, g.id, us[0].id, "custom", {}, "t2")
    service.cast_vote(db, p2["id"], us[0].id, "yes")
    service.cast_vote(db, p2["id"], us[1].id, "yes")
    service.cast_vote(db, p2["id"], us[2].id, "no")
    api.close_due_votes(db, utcnow() + timedelta(days=30))
    r = api.vote_result(db, p2["id"])
    assert r["status"] == "passed"  # 2 of 3 yes = two-thirds, quorum 3/4


def test_unanimous_and_charter_change_by_vote(db, team):
    us, g = team
    service.create_charter(db, g.id, us[0].id, "small_team", None)
    p = api.propose(db, g.id, us[0].id, "change_charter", {"template": "standard", "rules": {"duration_hours": 24}}, "relax")
    for u in us[:3]:
        service.cast_vote(db, p["id"], u.id, "yes")
    service.cast_vote(db, p["id"], us[3].id, "abstain")
    assert api.vote_result(db, p["id"])["status"] == "failed"  # unanimity needs every yes
    p = api.propose(db, g.id, us[0].id, "change_charter", {"template": "standard", "rules": {"duration_hours": 24}}, "relax")
    for u in us:
        service.cast_vote(db, p["id"], u.id, "yes")
    assert api.charter_rules(db, g.id)["duration_hours"] == 24
    assert service.current_charter(db, g.id).version == 2


def test_admit_member_and_agents_cannot_vote(client, db, team, make_user):
    us, g = team
    newbie = make_user("New")
    bot = make_user("Bot", is_agent=True)
    groups.add_member(db, g.id, bot.id)
    db.commit()
    r = client.post(f"/v1/governance/groups/{g.id}/proposals", headers=auth(us[0]),
                    json={"action": "admit_member", "payload": {"user_id": newbie.id}, "title": "admit"})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert client.post(f"/v1/governance/proposals/{pid}/vote", headers=auth(bot), json={"choice": "yes"}).status_code == 403
    assert client.post(f"/v1/governance/proposals/{pid}/vote", headers=auth(newbie), json={"choice": "yes"}).status_code == 403
    assert client.get(f"/v1/governance/proposals/{pid}", headers=auth(newbie)).status_code == 403
    for u in us:
        assert client.post(f"/v1/governance/proposals/{pid}/vote", headers=auth(u), json={"choice": "yes"}).status_code == 201
    db.expire_all()
    assert groups.is_member(db, g.id, newbie.id)
    assert client.get(f"/v1/governance/proposals/{pid}", headers=auth(us[0])).json()["status"] == "passed"


def test_dispute_group_vote_resolves(db, team):
    us, g = team
    d = api.open_dispute(db, us[0].id, "contribution", "c1", [us[1].id], "I wrote it", group_id=g.id)
    assert d["step"] == 1
    for u in us:
        service.cast_vote(db, d["proposal_id"], u.id, "yes")
    assert api.dispute_status(db, d["id"])["status"] == "resolved"
    assert _events(db, "governance.dispute_resolved")[0]["outcome"] == "group_vote"


def test_dispute_mediation_conflicts_and_arbitration(db, team, make_user):
    us, g = team
    insider = us[3]  # shares a group with the parties: excluded
    outsider = make_user("Mediator")
    d = api.open_dispute(db, us[0].id, "escrow", "e1", [us[1].id], "pay me", group_id=g.id, money=True)
    for u in us[:2]:
        service.cast_vote(db, d["proposal_id"], u.id, "no")
    service.cast_vote(db, d["proposal_id"], us[2].id, "no")
    service.cast_vote(db, d["proposal_id"], us[3].id, "no")
    assert api.dispute_status(db, d["id"])["status"] == "awaiting_mediator"
    disputes.volunteer(db, insider.id)
    assert api.dispute_status(db, d["id"])["status"] == "awaiting_mediator"
    disputes.volunteer(db, outsider.id)
    st = api.dispute_status(db, d["id"])
    assert st["status"] == "mediation" and st["step"] == 2
    disputes.add_note(db, d["id"], outsider.id, "private thought")
    with pytest.raises(HTTPException):
        disputes.notes(db, d["id"], us[0].id)
    with pytest.raises(HTTPException):
        disputes.propose_resolution(db, d["id"], us[0].id, "x")
    disputes.propose_resolution(db, d["id"], outsider.id, "split 50/50")
    disputes.respond(db, d["id"], us[0].id, True)
    disputes.respond(db, d["id"], us[1].id, False)
    st = api.dispute_status(db, d["id"])
    assert st["status"] == "arbitration_referred" and st["step"] == 3 and "not an arbitrator" in st["arbitration"]["note"]


def test_mediation_accepted_and_non_money_unresolved(db, team, make_user):
    us, _g = team
    med = make_user("M")
    disputes.volunteer(db, med.id)
    d = api.open_dispute(db, us[0].id, "ledger", "x", [us[1].id], "s")  # no group: straight to mediation
    assert d["status"] == "mediation"
    disputes.propose_resolution(db, d["id"], med.id, "r")
    disputes.respond(db, d["id"], us[0].id, True)
    disputes.respond(db, d["id"], us[1].id, True)
    assert api.dispute_status(db, d["id"])["outcome"] == "mediation"
    d2 = api.open_dispute(db, us[0].id, "ledger", "y", [us[1].id], "s")
    disputes.propose_resolution(db, d2["id"], med.id, "r")
    disputes.respond(db, d2["id"], us[0].id, False)
    assert api.dispute_status(db, d2["id"])["status"] == "unresolved"
    assert len(_events(db, "governance.dispute_resolved")) == 2


def test_dispute_routes_private(client, db, team, make_user):
    us, _g = team
    out = make_user("Out")
    med = make_user("Med")
    disputes.volunteer(db, med.id)
    db.commit()
    r = client.post("/v1/governance/disputes", headers=auth(us[0]),
                    json={"subject_kind": "ledger", "subject_id": "z", "parties": [us[1].id], "statement": "s"})
    assert r.status_code == 201
    did = r.json()["id"]
    assert client.get(f"/v1/governance/disputes/{did}", headers=auth(out)).status_code == 403
    assert client.get(f"/v1/governance/disputes/{did}/notes", headers=auth(us[0])).status_code == 403
    assert client.post(f"/v1/governance/disputes/{did}/notes", headers=auth(med), json={"note": "n"}).status_code == 201
    assert client.get(f"/v1/governance/disputes/{did}/notes", headers=auth(med)).json()[0]["note"] == "n"
