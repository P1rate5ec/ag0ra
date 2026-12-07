import pytest

from agora.core import groups
from agora.modules.pilotmatch import api, service
from tests.conftest import auth

PILOT = {"title": "Cryo-EM particle picker", "tool_description": "AI tool for particle picking in cryo-EM",
         "field": "structural biology", "method": "cryo-EM", "time_needed": "4 hours",
         "offers": {"free_access": True, "coauthorship": False, "payment_minor": 50000, "support": "email"},
         "data_terms": {"where_data_stays": "lab workspace", "evaluation": "score"}, "target_labs": 2}


@pytest.fixture
def world(db, make_user, monkeypatch):
    maker = make_user("Maker")
    admins = [make_user(f"Admin{i}") for i in range(4)]
    gs = [groups.create_group(db, n, a.id, description=d) for n, a, d in [
        ("CryoLab", admins[0], "cryo-EM structural biology methods"),
        ("CryoTwo", admins[1], "structural biology cryo-EM particle work"),
        ("CryoThree", admins[2], "cryo-EM structural biology"),
        ("Linguists", admins[3], "syntax and phonology")]]
    db.commit()
    monkeypatch.setattr(service, "_people_boost", lambda db_, p: {})
    return maker, admins, gs


def optin(client, admin, g, cap=2):
    assert client.put(f"/v1/pilotmatch/groups/{g.id}/optin", json={"enabled": True, "monthly_cap": cap},
                      headers=auth(admin)).status_code == 200


def test_flow(client, world, db):
    maker, admins, gs = world
    for a, g in zip(admins, gs):
        optin(client, a, g)
    p = client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker)).json()
    assert p["status"] == "draft" and p["labs"] == []
    p = client.post(f"/v1/pilotmatch/pilots/{p['id']}/open", headers=auth(maker)).json()
    assert p["counts"]["invited"] == 2
    assert all("lab_name" not in lab for lab in p["labs"])  # anonymous until accepted
    boxes = [client.get("/v1/pilotmatch/inbox", headers=auth(a)).json() for a in admins]
    assert sum(len(b) for b in boxes) == 2
    i0, i1 = [i for i, b in enumerate(boxes) if b]
    assert i0 < 3 and i1 < 3
    inv = boxes[i0][0]["invite_id"]
    admins = [admins[i0], admins[i1], *[a for i, a in enumerate(admins) if i not in (i0, i1)]]
    # linguists (no fit) never invited
    assert client.get("/v1/pilotmatch/inbox", headers=auth(admins[3])).json() == []
    # maker cannot read invite directly
    assert client.get(f"/v1/pilotmatch/invites/{inv}", headers=auth(maker)).status_code == 404
    assert client.post(f"/v1/pilotmatch/invites/{inv}/accept", json={"accept_terms": False}, headers=auth(admins[0])).status_code == 400
    assert client.post(f"/v1/pilotmatch/invites/{inv}/accept", json={"accept_terms": True}, headers=auth(admins[3])).status_code == 404
    r = client.post(f"/v1/pilotmatch/invites/{inv}/accept", json={"accept_terms": True}, headers=auth(admins[0])).json()
    assert r["escrow_deal_id"], r
    assert r["status"] == "accepted" and r["agreement"]["sha256"] and "not legal advice" in r["agreement"]["statement"]
    client.post(f"/v1/pilotmatch/invites/{inv}/checkins", json={"status": "on_track", "hours_spent": 2, "note": "setup done"},
                headers=auth(admins[0]))
    fb = {"outcome": "partly", "time_saved_hours": 3, "blockers": "licence server", "publish_verdict": False}
    assert client.post(f"/v1/pilotmatch/invites/{inv}/feedback", json=fb, headers=auth(admins[1])).status_code == 404
    client.post(f"/v1/pilotmatch/invites/{inv}/feedback", json=fb, headers=auth(admins[0]))
    mv = client.get(f"/v1/pilotmatch/pilots/{p['id']}", headers=auth(maker)).json()
    lab = next(x for x in mv["labs"] if x["status"] == "completed")
    assert lab["lab_name"] and lab["feedback"]["outcome"] == "partly" and lab["checkins"][0]["note"] == "setup done"
    # private unless published
    assert client.get(f"/v1/pilotmatch/pilots/{p['id']}/verdicts", headers=auth(admins[2])).json() == []
    fb2 = {**fb, "publish_verdict": True, "verdict_text": "Promising, setup was slow"}
    client.post(f"/v1/pilotmatch/invites/{inv}/feedback", json=fb2, headers=auth(admins[0]))
    v = client.get(f"/v1/pilotmatch/pilots/{p['id']}/verdicts", headers=auth(admins[2])).json()
    assert v[0]["verdict"] == "Promising, setup was slow" and "blockers" not in v[0]
    # other maker cannot see pilot
    assert client.get(f"/v1/pilotmatch/pilots/{p['id']}", headers=auth(admins[2])).status_code == 404


def test_decline_refills_and_cap(client, world, db):
    maker, admins, gs = world
    for a, g in zip(admins, gs):
        optin(client, a, g, cap=1)
    p = client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker)).json()
    p = client.post(f"/v1/pilotmatch/pilots/{p['id']}/open", headers=auth(maker)).json()
    inv = p["labs"][0]["invite_id"]
    first_group = db.get(service.PMInvite, inv).group_id
    admin = admins[[g.id for g in gs].index(first_group)]
    client.post(f"/v1/pilotmatch/invites/{inv}/decline", headers=auth(admin))
    p2 = client.post(f"/v1/pilotmatch/pilots/{p['id']}/open", headers=auth(maker)).json()
    assert p2["counts"]["invited"] == 2 and p2["counts"]["declined"] == 1
    # monthly cap 1: a second pilot cannot invite groups already used this month
    q = client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker)).json()
    q = client.post(f"/v1/pilotmatch/pilots/{q['id']}/open", headers=auth(maker)).json()
    assert q["counts"]["invited"] == 0


def test_not_opted_in_and_agents(client, world, db, make_user):
    maker, admins, gs = world
    p = client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker)).json()
    assert client.post(f"/v1/pilotmatch/pilots/{p['id']}/open", headers=auth(maker)).json()["counts"]["invited"] == 0
    assert client.put(f"/v1/pilotmatch/groups/{gs[0].id}/optin", json={}, headers=auth(admins[1])).status_code == 403
    bot = make_user("bot")
    bot.is_agent = True
    db.commit()
    assert client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(bot)).status_code == 403


def test_export_delete(client, world, db):
    maker, _admins, _gs = world
    client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker))
    assert len(api.export_user_data(db, maker.id)["pilots"]) == 1
    api.delete_user_data(db, maker.id)
    assert api.export_user_data(db, maker.id)["pilots"] == []
