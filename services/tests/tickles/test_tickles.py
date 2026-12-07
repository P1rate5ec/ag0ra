from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import groups
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.modules.tickles import api as t_api
from agora.modules.tickles import service as svc
from agora.modules.tickles.models import TickleProposal
from tests.conftest import auth


@pytest.fixture
def world(db, make_user):
    """A group of 4 humans (threshold 2) plus one stranger."""
    members = [make_user(n) for n in ("Ann", "Ben", "Cy", "Di")]
    g = groups.create_group(db, "Dreamers", members[0].id, [m.id for m in members[1:]], ai_policy="read")
    db.commit()
    return g, members, make_user("Stranger")


def mk(client, g, user, visibility="private", kind="worldbuilding"):
    r = client.post("/v1/tickles", json={"group_id": g.id, "title": "What if the moon had oceans", "premise": "Tides twice as high.",
                                         "kind": kind, "visibility": visibility}, headers=auth(user))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def propose(client, tid, user, text="Cities float on rafts.", **extra):
    r = client.post(f"/v1/tickles/{tid}/proposals", json={"text": text, **extra}, headers=auth(user))
    assert r.status_code == 201, r.text
    return r.json()


def vote(client, pid, user, v="yes"):
    return client.post(f"/v1/tickles/proposals/{pid}/vote", json={"vote": v}, headers=auth(user))


def test_threshold_scaling():
    assert [svc.threshold_for(n) for n in (1, 2, 3, 4, 5, 9, 10)] == [1, 2, 2, 2, 3, 5, 5]
    assert [svc.threshold_for(n) for n in (11, 14, 15, 26, 110)] == [6, 7, 8, 9, 15]
    assert svc.threshold_for(0) == 1 and t_api.threshold_for(4) == 2


def test_create_requires_membership_and_detail_shape(client, world):
    g, (a, *_), stranger = world
    r = client.post("/v1/tickles", json={"group_id": g.id, "title": "Nope nope", "premise": "", "kind": "hypothetical",
                                         "visibility": "public"}, headers=auth(stranger))
    assert r.status_code == 404
    bad = client.post("/v1/tickles", json={"group_id": g.id, "title": "Bad kind", "kind": "poem", "visibility": "public"}, headers=auth(a))
    assert bad.status_code == 422
    tid = mk(client, g, a)
    body = client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()
    assert body["canon"] == [] and body["threshold"] == 2 and body["member_count"] == 4
    assert body["reality_meter"] == {"median": None, "count": 0} and body["status"] == "open" and body["created_at"]


def test_private_is_404_for_strangers(client, world):
    g, (a, b, *_), stranger = world
    tid = mk(client, g, a, "private")
    pid = propose(client, tid, b)["id"]
    h = auth(stranger)
    assert client.get(f"/v1/tickles/{tid}", headers=h).status_code == 404
    assert client.get(f"/v1/tickles/{tid}/proposals", headers=h).status_code == 404
    assert client.post(f"/v1/tickles/{tid}/proposals", json={"text": "hi"}, headers=h).status_code == 404
    assert vote(client, pid, stranger).status_code == 404
    assert client.post(f"/v1/tickles/{tid}/reality", json={"score": 5}, headers=h).status_code == 404
    assert client.get("/v1/tickles", headers=h).json()["items"] == []
    assert client.get(f"/v1/tickles?group_id={g.id}", headers=h).json()["items"] == []
    assert [t["id"] for t in client.get("/v1/tickles", headers=auth(b)).json()["items"]] == [tid]


def test_public_stranger_can_propose_not_vote(client, world):
    g, (a, b, c, _), stranger = world
    tid = mk(client, g, a, "public")
    mk(client, g, a, "private")
    items = client.get("/v1/tickles", headers=auth(stranger)).json()["items"]
    assert [t["id"] for t in items] == [tid] and items[0]["is_member"] is False
    assert len(client.get("/v1/tickles?visibility=private", headers=auth(a)).json()["items"]) == 1
    p = propose(client, tid, stranger, "An outsider idea.")
    assert p["status"] == "open" and p["by_agent"] is False
    assert vote(client, p["id"], stranger).status_code == 403
    assert vote(client, p["id"], b).json()["yes"] == 1
    assert vote(client, p["id"], c).json()["status"] == "accepted"


def test_blocked_stranger_cannot_see_public_tickle(client, world, monkeypatch):
    g, (a, *_), stranger = world
    tid = mk(client, g, a, "public")
    from agora.modules.moderation import api as mod

    monkeypatch.setattr(mod, "is_blocked", lambda db, x, y: {x, y} == {a.id, stranger.id})
    assert client.get(f"/v1/tickles/{tid}", headers=auth(stranger)).status_code == 404
    assert client.get("/v1/tickles", headers=auth(stranger)).json()["items"] == []
    assert client.post(f"/v1/tickles/{tid}/proposals", json={"text": "hi"}, headers=auth(stranger)).status_code == 404


def test_moderation_filter_rejects_text(client, world, monkeypatch):
    g, (a, *_), _ = world
    tid = mk(client, g, a)
    from agora.modules.moderation import api as mod

    monkeypatch.setattr(mod, "check_text", lambda text: (False, ["nasty"]))
    assert client.post(f"/v1/tickles/{tid}/proposals", json={"text": "bad words"}, headers=auth(a)).status_code == 400


def test_agent_may_propose_but_not_vote(client, db, world, make_user):
    g, (a, b, *_), _ = world
    bot = make_user("Bot", is_agent=True, owner_user_id=a.id)
    groups.add_member(db, g.id, bot.id)
    db.commit()
    tid = mk(client, g, a)
    assert client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()["member_count"] == 4  # agents are not voters
    p = propose(client, tid, bot, "The bots suggest tide farms.")
    assert p["by_agent"] is True
    assert vote(client, p["id"], bot).status_code == 403
    assert client.post(f"/v1/tickles/{tid}/reality", json={"score": 50}, headers=auth(bot)).status_code == 403
    vote(client, p["id"], a)
    assert vote(client, p["id"], b).json()["status"] == "accepted"
    assert client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()["canon"][0]["by_agent"] is True


def test_acceptance_into_canon_in_order_with_event_and_notification(client, db, world):
    g, (a, b, c, d), _ = world
    tid = mk(client, g, a)
    p1, p2 = propose(client, tid, a, "First."), propose(client, tid, b, "Second.")
    assert p1["threshold"] == 2 and p1["yes"] == 0
    for p in (p2, p1):  # second proposal is accepted first, so it comes first on the page
        r = vote(client, p["id"], c)
        assert r.status_code == 200 and r.json()["status"] == "open" and r.json()["my_vote"] == "yes"
        assert vote(client, p["id"], d).json()["status"] == "accepted"
    canon = client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()["canon"]
    assert [(e["position"], e["text"]) for e in canon] == [(1, "Second."), (2, "First.")]
    assert [e["text"] for e in t_api.canon_of(db, tid)] == ["Second.", "First."]
    assert vote(client, p1["id"], a).status_code == 409  # closed
    log = db.execute(select(EventLog).order_by(EventLog.created_at)).scalars().all()
    assert sorted(e.payload["position"] for e in log if e.type == "tickles.proposal_accepted") == [1, 2]
    notes = [e.payload for e in log if e.type == "notify" and e.payload["kind"] == "tickles.proposal_accepted"]
    assert sorted(n["user_id"] for n in notes) == sorted([b.id, a.id])
    got = client.get(f"/v1/tickles/{tid}/proposals?status=accepted", headers=auth(a)).json()["items"]
    assert len(got) == 2 and client.get(f"/v1/tickles/{tid}/proposals?status=open", headers=auth(a)).json()["items"] == []


def test_rejection_when_threshold_unreachable(client, world):
    g, (a, b, c, d), _ = world
    tid = mk(client, g, a)
    p = propose(client, tid, a)
    assert vote(client, p["id"], b, "no").json()["status"] == "open"
    assert vote(client, p["id"], c, "no").json()["status"] == "open"  # 2 left, 2 needed: still reachable
    r = vote(client, p["id"], d, "no").json()
    assert r["status"] == "rejected" and r["no"] == 3 and r["close_reason"] == "outvoted"
    assert client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()["canon"] == []
    assert len(client.get(f"/v1/tickles/{tid}/proposals?status=rejected", headers=auth(a)).json()["items"]) == 1


def test_vote_change_counts_once(client, world):
    g, (a, b, c, _), _ = world
    tid = mk(client, g, a)
    p = propose(client, tid, a)
    assert vote(client, p["id"], b, "no").json()["no"] == 1
    r = vote(client, p["id"], b, "yes").json()
    assert (r["yes"], r["no"], r["status"], r["my_vote"]) == (1, 0, "open", "yes")
    assert vote(client, p["id"], b, "yes").json()["yes"] == 1  # same member again: still one vote
    assert vote(client, p["id"], c, "yes").json()["status"] == "accepted"
    assert client.post(f"/v1/tickles/proposals/{p['id']}/vote", json={"vote": "maybe"}, headers=auth(b)).status_code == 422


def test_expiry(client, db, world):
    g, (a, b, c, _), _ = world
    tid = mk(client, g, a)
    old, fresh, lazy = propose(client, tid, a, "Old."), propose(client, tid, a, "Fresh."), propose(client, tid, a, "Lazy.")
    assert svc.expire_due(db, utcnow() + timedelta(days=13)) == 0
    for pid in (old["id"], lazy["id"]):
        db.get(TickleProposal, pid).created_at = utcnow() - timedelta(days=15)
    db.commit()
    r = vote(client, lazy["id"], b).json()  # voting on an overdue proposal closes it instead
    assert r["status"] == "rejected" and r["close_reason"] == "expired" and r["yes"] == 0
    assert t_api.expire_due(db, utcnow()) == 1
    db.commit()
    rows = {p["id"]: p for p in client.get(f"/v1/tickles/{tid}/proposals", headers=auth(a)).json()["items"]}
    assert rows[old["id"]]["status"] == "rejected" and rows[fresh["id"]]["status"] == "open"
    assert vote(client, old["id"], c).status_code == 409


def test_branching_and_reality_meter(client, world):
    g, (a, b, c, d), stranger = world
    tid = mk(client, g, a, "public", kind="scifi_real")
    p = propose(client, tid, a, "Trunk.")
    vote(client, p["id"], a)
    root = vote(client, p["id"], b).json()["canon_id"]
    assert client.post(f"/v1/tickles/{tid}/proposals", json={"text": "x", "parent_canon_id": "nope"}, headers=auth(a)).status_code == 400
    fork = propose(client, tid, c, "Alternative branch.", parent_canon_id=root)
    vote(client, fork["id"], a)
    vote(client, fork["id"], b)
    canon = client.get(f"/v1/tickles/{tid}", headers=auth(a)).json()["canon"]
    assert canon[1]["parent_canon_id"] == root and canon[0]["parent_canon_id"] is None
    for u, s in ((a, 10), (b, 40), (c, 90), (a, 20)):  # a re-rates: one rating per member
        r = client.post(f"/v1/tickles/{tid}/reality", json={"score": s}, headers=auth(u))
        assert r.status_code == 200
    assert r.json()["reality_meter"] == {"median": 40.0, "count": 3}
    assert client.post(f"/v1/tickles/{tid}/reality", json={"score": 101}, headers=auth(d)).status_code == 422
    assert client.post(f"/v1/tickles/{tid}/reality", json={"score": 50}, headers=auth(stranger)).status_code == 403
    other = mk(client, g, a, kind="hypothetical")
    assert client.post(f"/v1/tickles/{other}/reality", json={"score": 50}, headers=auth(a)).status_code == 400


def test_expire_due_is_a_registered_periodic_job(client, world, db):
    from agora import jobs

    job = {j.name: j for j in jobs.all_jobs()}["tickles.expire_due"]
    assert job.available and job.func is t_api.expire_due and job.interval == 3600 and job.source == "tickles.api"
    assert t_api.PERIODIC_JOBS == [("tickles.expire_due", t_api.expire_due, 3600)]
    g, (a, b, *_), _stranger = world
    tid = mk(client, g, a)
    old, fresh = propose(client, tid, a, "Old one."), propose(client, tid, b, "Fresh one.")
    now = utcnow()
    assert job.run(db, now) == 0  # nothing is due yet
    assert job.run(db, now + timedelta(days=14, minutes=1)) == 2  # the worker's `now` is what decides
    db.rollback()
    row = db.get(TickleProposal, old["id"])
    row.created_at = now - timedelta(days=15)
    row.expires_at = now - timedelta(days=1)
    db.commit()
    assert job.run(db, now) == 1
    db.commit()
    items = {p["id"]: p for p in client.get(f"/v1/tickles/{tid}/proposals", headers=auth(a)).json()["items"]}
    assert (items[old["id"]]["status"], items[old["id"]]["close_reason"]) == ("rejected", "expired")
    assert items[fresh["id"]]["status"] == "open"
    assert job.run(db, now) == 0
