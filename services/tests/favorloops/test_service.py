import pytest
from fastapi import HTTPException

from agora.modules.favorloops import api, service
from tests.conftest import auth

T = "Reviewed my statistics code and found the off-by-one that blocked the whole analysis, saved days."


def item(db, user, kind, title, tags, cat="skill", hours=1.0):
    return service.create_item(db, user.id, kind, cat, title, title, tags, hours)


@pytest.fixture
def trio(db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    item(db, a, "offer", "statistics code review python", ["stats"], "code_review")
    item(db, a, "need", "proofreading latex thesis chapter", ["latex"], "proofreading")
    item(db, b, "offer", "proofreading latex thesis chapter", ["latex"], "proofreading")
    item(db, b, "need", "compute gpu hours training", ["gpu"], "compute")
    item(db, c, "offer", "compute gpu hours training", ["gpu"], "compute")
    item(db, c, "need", "statistics code review python", ["stats"], "code_review")
    db.commit()
    return a, b, c


def test_guard_sends_to_review(db, make_user):
    u = make_user()
    i = service.create_item(db, u.id, "offer", "reagent", "Spare human serum samples", "", [], 1)
    assert i.status == "review" and "human_samples" in i.review_reasons


def test_full_loop_lifecycle_creates_assists(db, trio):
    a, b, c = trio
    ids = api.find_loops(db)
    assert len(ids) == 1 and api.find_loops(db) == []  # items reserved
    loop = service.loop_view(db, ids[0], a.id)
    assert loop["size"] == 3
    for u in (a, b):
        service.respond(db, ids[0], u.id, True)
    assert service.loop_view(db, ids[0], a.id)["status"] == "proposed"
    service.respond(db, ids[0], c.id, True)
    assert service.loop_view(db, ids[0], a.id)["status"] == "active"
    legs = service.loop_view(db, ids[0], a.id)["legs"]
    mine = next(lg for lg in legs if lg["you_get"])
    with pytest.raises(HTTPException):
        service.confirm_leg(db, mine["id"], a.id, "done", "thanks")
    giver_leg = next(lg for lg in legs if lg["you_give"])
    with pytest.raises(HTTPException):  # giver cannot confirm receipt
        service.confirm_leg(db, giver_leg["id"], a.id, "done", T)
    v = service.confirm_leg(db, mine["id"], a.id, "done", T)
    assert next(lg for lg in v["legs"] if lg["id"] == mine["id"])["assist_id"]
    service.confirm_leg(db, giver_leg["id"], b.id if giver_leg["receiver_id"] == b.id else c.id, "failed", "no show")
    third = next(lg for lg in legs if not lg["you_give"] and not lg["you_get"])
    service.confirm_leg(db, third["id"], third["receiver_id"], "done", T)
    assert service.loop_view(db, ids[0], a.id)["status"] == "completed"


def test_decline_releases_items(db, trio):
    a, _b, _c = trio
    lid = api.find_loops(db)[0]
    service.respond(db, lid, a.id, False)
    assert len(api.find_loops(db)) == 1  # items free again


def test_routes_ownership_and_agent_draft(client, db, make_user):
    u, o = make_user(), make_user()
    agent = make_user(is_agent=True, owner_user_id=u.id)
    r = client.post("/v1/favorloops/items", json={"kind": "offer", "title": "proofreading", "hours": 1}, headers=auth(agent))
    assert r.status_code == 200 and r.json()["status"] == "draft"
    iid = r.json()["id"]
    assert client.post(f"/v1/favorloops/items/{iid}/approve", headers=auth(agent)).status_code == 403
    assert client.post(f"/v1/favorloops/items/{iid}/approve", headers=auth(o)).status_code == 404
    assert client.post(f"/v1/favorloops/items/{iid}/approve", headers=auth(u)).json()["status"] == "open"
    assert client.get("/v1/favorloops/review", headers=auth(u)).status_code == 403
    assert client.get("/v1/favorloops/loops/nope", headers=auth(u)).status_code == 404


def test_user_deleted_cancels(db, trio):
    from agora.core import events

    a, b, _c = trio
    lid = api.find_loops(db)[0]
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert service.loop_view(db, lid, b.id)["status"] == "cancelled"
    assert api.export_user_data(db, a.id)["items"] == []
