import json
from datetime import UTC, datetime, timedelta

import pytest

from agora.core import events
from agora.core.models import GroupMember
from agora.modules.integrations.models import IntegrationWork
from agora.modules.outsideear import api
from agora.modules.outsideear.models import Conversation, EarMessage, EarRequest
from agora.modules.profile.models import Persona, Profile
from tests.conftest import auth

SITUATION = "My supervisor wants to move me off my first-author paper and give it to a new postdoc."
TOPICS = "authorship disputes and supervisor conflict"


def _setup(db, user, pen, stage=""):
    db.add(Persona(user_id=user.id, pen_name=pen, enabled=True, show_badges=[]))
    db.add(Profile(user_id=user.id, career_stage=stage))
    db.commit()


def _work(db, user, doi, keys=()):
    db.add(IntegrationWork(user_id=user.id, source="openalex", external_id=f"W{user.id}{doi}", doi=doi, title="t",
                           coauthor_keys=list(keys), created_at=datetime.now(UTC)))
    db.commit()


@pytest.fixture
def world(db, make_user, client, monkeypatch):
    req = make_user("Junior Person", email="junior@uni-a.edu", orcid="0000-0000-0000-0001")
    _setup(db, req, "SmallFinch", "phd_student")
    boss = make_user("Big Boss", email="boss@uni-boss.edu", orcid="0000-0000-0000-0002")
    names = ["clean", "group", "conn", "coauthor", "samedomain", "bossdomain", "bosscoauthor"]
    emails = {"samedomain": "x@uni-a.edu", "bossdomain": "y@uni-boss.edu"}
    adv = {}
    for n in names:
        u = make_user(f"Senior {n}", email=emails.get(n, f"{n}@inst-{n}.org"))
        _setup(db, u, f"Pen{n}", "faculty")
        r = client.put("/v1/outsideear/adviser", json={"topics": ["authorship disputes", "lab management"],
                                                         "monthly_capacity": 2}, headers=auth(u))
        assert r.status_code == 200, r.text
        adv[n] = u
    db.add(GroupMember(group_id="g", user_id=req.id))
    db.add(GroupMember(group_id="g", user_id=adv["group"].id))
    db.commit()
    _work(db, adv["coauthor"], "10.1/shared")
    _work(db, req, "10.1/shared")
    _work(db, adv["bosscoauthor"], "10.1/b", keys=["https://orcid.org/0000-0000-0000-0002"])
    from agora.modules.requests import api as req_api

    real = req_api.connections_of
    monkeypatch.setattr(req_api, "connections_of",
                        lambda db_, uid: [adv["conn"].id] if uid == req.id else ([req.id] if uid == adv["conn"].id else real(db_, uid)))
    return {"req": req, "boss": boss, "adv": adv}


def _ask(client, w, parties=("boss@uni-boss.edu",)):
    r = client.post("/v1/outsideear/requests", json={"situation": SITUATION, "topics": TOPICS,
                                                     "named_parties": list(parties)}, headers=auth(w["req"]))
    assert r.status_code == 201, r.text
    return r.json()


def _offered(client, w):
    return {n for n, u in w["adv"].items() if client.get("/v1/outsideear/offers", headers=auth(u)).json()}


def test_only_seniors_volunteer(client, make_user, db):
    u = make_user()
    _setup(db, u, "Junior2", "phd_student")
    r = client.put("/v1/outsideear/adviser", json={"topics": ["x"]}, headers=auth(u))
    assert r.status_code == 400


def test_matching_excludes_every_tie(client, world):
    _ask(client, world)
    assert _offered(client, world) == {"clean"}


def test_flow_and_no_identity_leaks(client, world, db):
    w = world
    req_view = _ask(client, w, parties=("boss@uni-boss.edu", "Big Boss", "uni-boss.edu"))
    assert "named_parties" not in req_view and "boss" not in json.dumps(req_view).lower()
    clean = w["adv"]["clean"]
    offers = client.get("/v1/outsideear/offers", headers=auth(clean)).json()
    blob = json.dumps(offers)
    assert w["req"].id not in blob and "SmallFinch" not in blob and "Boss" not in blob
    r = client.post(f"/v1/outsideear/offers/{offers[0]['offer_id']}/respond", json={"accept": True}, headers=auth(clean))
    cid = r.json()["conversation_id"]
    assert client.post(f"/v1/outsideear/conversations/{cid}/messages", json={"body": "What happened?"}, headers=auth(clean)).status_code == 201
    assert client.post(f"/v1/outsideear/conversations/{cid}/messages", json={"body": "Long story."}, headers=auth(w["req"])).status_code == 201
    req_side = client.get(f"/v1/outsideear/conversations/{cid}", headers=auth(w["req"])).json()
    adv_side = client.get(f"/v1/outsideear/conversations/{cid}", headers=auth(clean)).json()
    assert req_side["counterpart"]["pen_name"] == "Penclean" and adv_side["counterpart"]["pen_name"] == "SmallFinch"
    assert "not legal" in req_side["framing"] and "emergency" in req_side["crisis"]
    req_blob = json.dumps([req_side, client.get("/v1/outsideear/requests", headers=auth(w["req"])).json()])
    adv_blob = json.dumps([adv_side, client.get("/v1/outsideear/offers", headers=auth(clean)).json()])
    personas = {p.user_id: p.id for p in db.query(Persona).all()}
    for s in (clean.id, clean.email, clean.display_name, personas[clean.id]):
        assert s not in req_blob
    for s in (w["req"].id, w["req"].email, w["req"].display_name, personas[w["req"].id], "Big Boss", "uni-boss.edu"):
        assert s not in adv_blob
    # other offered-but-not-chosen advisers see nothing; the request id never reaches the adviser
    assert req_view["id"] not in adv_blob


def test_pass_offers_next_then_no_match(client, world, db):
    w = world
    rid = _ask(client, w, parties=())["id"]
    # without named parties, boss-tied advisers become eligible; group/conn/coauthor/samedomain never are
    first = _offered(client, w)
    assert first and first <= {"clean", "bossdomain", "bosscoauthor"}
    for _ in range(5):
        for n in list(_offered(client, w)):
            off = client.get("/v1/outsideear/offers", headers=auth(w["adv"][n])).json()[0]
            client.post(f"/v1/outsideear/offers/{off['offer_id']}/respond", json={"accept": False}, headers=auth(w["adv"][n]))
    assert db.get(EarRequest, rid).status == "no_match"


def test_capacity(client, world, db):
    w = world
    clean = w["adv"]["clean"]
    client.put("/v1/outsideear/adviser", json={"topics": ["authorship disputes"], "monthly_capacity": 1}, headers=auth(clean))
    db.add(Conversation(request_id="r0", requester_id="someone", adviser_id=clean.id, requester_pid="a", adviser_pid="b",
                        month=datetime.now(UTC).strftime("%Y-%m"), expires_at=datetime.now(UTC)))
    db.commit()
    _ask(client, w)
    assert _offered(client, w) == set()


def test_encrypted_at_rest_and_expiry(client, world, db):
    w = world
    rid = _ask(client, w)["id"]
    clean = w["adv"]["clean"]
    off = client.get("/v1/outsideear/offers", headers=auth(clean)).json()[0]
    cid = client.post(f"/v1/outsideear/offers/{off['offer_id']}/respond", json={"accept": True}, headers=auth(clean)).json()["conversation_id"]
    client.post(f"/v1/outsideear/conversations/{cid}/messages", json={"body": "secret words here"}, headers=auth(w["req"]))
    row = db.get(EarRequest, rid)
    assert "supervisor" not in row.situation_enc and "boss" not in row.named_parties_enc
    assert all("secret" not in m.body_enc for m in db.query(EarMessage).all())
    c = db.get(Conversation, cid)
    c.expires_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()
    view = client.get(f"/v1/outsideear/conversations/{cid}", headers=auth(w["req"])).json()
    assert view["status"] == "closed" and view["messages"] == []
    assert client.post(f"/v1/outsideear/conversations/{cid}/messages", json={"body": "x"}, headers=auth(w["req"])).status_code == 409


def test_identical_404s(client, world, make_user):
    w = world
    rid = _ask(client, w)["id"]
    clean = w["adv"]["clean"]
    off = client.get("/v1/outsideear/offers", headers=auth(clean)).json()[0]
    cid = client.post(f"/v1/outsideear/offers/{off['offer_id']}/respond", json={"accept": True}, headers=auth(clean)).json()["conversation_id"]
    stranger = make_user()
    pairs = [
        (f"/v1/outsideear/conversations/{cid}", "/v1/outsideear/conversations/nope", "get", None),
        (f"/v1/outsideear/requests/{rid}", "/v1/outsideear/requests/nope", "get", None),
        (f"/v1/outsideear/offers/{off['offer_id']}/respond", "/v1/outsideear/offers/nope/respond", "post", {"accept": True}),
        (f"/v1/outsideear/conversations/{cid}/report", "/v1/outsideear/conversations/nope/report", "post", {}),
    ]
    for real, fake, method, body in pairs:
        kw = {"json": body} if body is not None else {}
        a = getattr(client, method)(real, headers=auth(stranger), **kw)
        b = getattr(client, method)(fake, headers=auth(stranger), **kw)
        assert a.status_code == b.status_code == 404 and a.json() == b.json() == {"detail": "not found"}
    # a taken offer looks missing to the adviser too
    again = client.post(f"/v1/outsideear/offers/{off['offer_id']}/respond", json={"accept": True}, headers=auth(clean))
    assert again.json() == {"detail": "not found"}


def test_thanks_feeds_assists_only_with_consent(client, world, monkeypatch):
    w = world
    _ask(client, w)
    clean = w["adv"]["clean"]
    off = client.get("/v1/outsideear/offers", headers=auth(clean)).json()[0]
    cid = client.post(f"/v1/outsideear/offers/{off['offer_id']}/respond", json={"accept": True}, headers=auth(clean)).json()["conversation_id"]
    calls = []
    from agora.modules.assists import api as assists_api

    monkeypatch.setattr(assists_api, "give", lambda db, g, r, t, **kw: calls.append((g, r, t, kw)) or {"id": "as1"})
    r = client.post(f"/v1/outsideear/conversations/{cid}/thanks", json={"text": "Thank you", "count_on_profile": True}, headers=auth(w["req"]))
    assert r.status_code == 400 and not calls
    r = client.post(f"/v1/outsideear/conversations/{cid}/thanks", json={"text": "Thank you", "count_on_profile": True,
                                                                         "reveal_identity_ack": True}, headers=auth(w["req"]))
    assert r.status_code == 201 and r.json()["assist_id"] == "as1"
    assert calls[0][0] == w["req"].id and calls[0][1] == clean.id
    assert client.post(f"/v1/outsideear/conversations/{cid}/thanks", json={"text": "x"}, headers=auth(clean)).status_code == 404


def test_export_and_user_deleted(client, world, db):
    w = world
    _ask(client, w)
    out = api.export_user_data(db, w["req"].id)
    assert out["requests"][0]["named_parties"] == ["boss@uni-boss.edu"]  # only the requester sees their own list
    events.publish(db, "user.deleted", {"user_id": w["req"].id})
    db.commit()
    assert api.export_user_data(db, w["req"].id) == {"adviser": None, "requests": [], "conversations": []}
    assert _offered(client, w) == set()
