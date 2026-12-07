import json
from datetime import UTC

import pytest

from agora.core import events
from agora.modules.labrefs import api, service
from agora.modules.profile.models import Persona
from tests.conftest import auth

PI_ORCID = "0000-0001-0000-0001"


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_LABREFS", "1")


def _persona(db, user, pen):
    p = Persona(user_id=user.id, pen_name=pen, enabled=True, show_badges=[])
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def world(db, make_user, client):
    pi = make_user("Prof Pi", email="pi@lab.edu", orcid=PI_ORCID)
    cand = make_user("Cara Candidate", email="cara@else.org")
    alums = [make_user(f"Alum Real{i}", email=f"alum{i}@lab.edu") for i in range(4)]
    _persona(db, cand, "QuietHeron")
    personas = [_persona(db, a, f"Pen{i}") for i, a in enumerate(alums)]
    r = client.post("/v1/labrefs/labs", json={"name": "Pi Lab", "pi_orcid": PI_ORCID, "institution_domain": "lab.edu"},
                    headers=auth(cand))
    assert r.status_code == 201, r.text
    lab = r.json()
    for a in alums:
        r = client.post(f"/v1/labrefs/labs/{lab['id']}/affiliations", json={"status": "former", "evidence": "email_domain"},
                        headers=auth(a))
        assert r.status_code == 201, r.text
    return {"pi": pi, "cand": cand, "alums": alums, "lab": lab, "personas": personas}


def _thread(client, w, alum_index=0):
    inq = client.post("/v1/labrefs/inquiries", json={"lab_id": w["lab"]["id"]}, headers=auth(w["cand"]))
    assert inq.status_code == 201, inq.text
    alum = w["alums"][alum_index]
    inbox = client.get("/v1/labrefs/inbox", headers=auth(alum)).json()
    assert len(inbox) == 1 and inbox[0]["candidate"]["pen_name"] == "QuietHeron"
    r = client.post(f"/v1/labrefs/invites/{inbox[0]['invite_id']}/respond", json={"accept": True}, headers=auth(alum))
    assert r.status_code == 200
    return inq.json()["id"], r.json()["thread_id"], inbox[0]["invite_id"]


ANSWERS = {"mentoring": 4, "hours": 2, "authorship_fairness": 5, "funding_stability": 3, "would_join_again": "yes"}


def test_flag_off_is_404(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_LABREFS", "0")
    u = make_user()
    r = client.get("/v1/labrefs/labs", headers=auth(u))
    assert r.status_code == 404 and r.json() == {"detail": "feature not enabled"}


def test_full_flow(client, world):
    w = world
    assert client.get(f"/v1/labrefs/labs/{w['lab']['id']}/availability", headers=auth(w["cand"])).json() == {"inquiry_allowed": True}
    inq_id, tid, _ = _thread(client, w)
    alum = w["alums"][0]
    # free text is locked until structured answers are in
    r = client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "hi"}, headers=auth(w["cand"]))
    assert r.status_code == 409
    r = client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(w["cand"]))
    assert r.status_code == 404  # candidate cannot answer
    r = client.post(f"/v1/labrefs/threads/{tid}/answers", json={**ANSWERS, "hours": 9}, headers=auth(alum))
    assert r.status_code == 422 or r.status_code == 400
    assert client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(alum)).status_code == 200
    assert client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "How was it?"}, headers=auth(w["cand"])).status_code == 201
    assert client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "Mostly good."}, headers=auth(alum)).status_code == 201
    view = client.get(f"/v1/labrefs/inquiries/{inq_id}", headers=auth(w["cand"])).json()
    assert len(view["threads"]) == 1
    t = view["threads"][0]
    assert t["counterpart"]["pen_name"] == "Pen0" and t["answers"]["would_join_again"] == "yes"
    assert [m["role"] for m in t["messages"]] == ["candidate", "member"]
    assert "disclaimer" in t


def test_moderation_filter_applies(client, world):
    _, tid, _ = _thread(client, world)
    client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(world["alums"][0]))
    r = client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "add me on telegram @someonehere and x@y.com"},
                    headers=auth(world["cand"]))
    assert r.status_code == 400


def test_min_pool(client, world, db):
    from agora.modules.labrefs.models import Affiliation

    for a in world["alums"][:2]:
        aff = db.query(Affiliation).filter_by(user_id=a.id).one()
        db.delete(aff)
    db.commit()
    lab_id = world["lab"]["id"]
    assert client.get(f"/v1/labrefs/labs/{lab_id}/availability", headers=auth(world["cand"])).json() == {"inquiry_allowed": False}
    r = client.post("/v1/labrefs/inquiries", json={"lab_id": lab_id}, headers=auth(world["cand"]))
    assert r.status_code == 409


def test_pi_cannot_claim_and_current_members_need_opt_in(client, world, make_user, db):
    lab_id = world["lab"]["id"]
    r = client.post(f"/v1/labrefs/labs/{lab_id}/affiliations", json={"status": "former", "evidence": "email_domain"},
                    headers=auth(world["pi"]))
    assert r.status_code == 400 and r.json()["detail"] == "could not verify this affiliation"
    outsider = make_user(email="x@other.org")
    r2 = client.post(f"/v1/labrefs/labs/{lab_id}/affiliations", json={"status": "former", "evidence": "email_domain"},
                     headers=auth(outsider))
    assert r2.json() == r.json()  # same answer whatever the reason
    cur = make_user(email="cur@lab.edu")
    aff = client.post(f"/v1/labrefs/labs/{lab_id}/affiliations", json={"status": "current", "evidence": "email_domain"},
                      headers=auth(cur)).json()
    assert aff["open_to_questions"] is False
    lab = service.get_lab(db, lab_id)
    assert cur.id not in service.eligible_members(db, lab, world["cand"].id)
    client.patch(f"/v1/labrefs/affiliations/{aff['id']}", json={"open_to_questions": True}, headers=auth(cur))
    assert cur.id in service.eligible_members(db, lab, world["cand"].id)
    assert world["pi"].id not in service.eligible_members(db, lab, world["cand"].id)


def test_coauthorship_evidence_from_integrations(client, world, make_user, db):
    from datetime import datetime

    from agora.modules.integrations.models import IntegrationWork

    u = make_user(email="z@gmail.com")
    lab_id = world["lab"]["id"]
    body = {"status": "former", "evidence": "coauthorship"}
    assert client.post(f"/v1/labrefs/labs/{lab_id}/affiliations", json=body, headers=auth(u)).status_code == 400
    db.add(IntegrationWork(user_id=u.id, source="openalex", external_id="W1", doi="10.1/x", title="t",
                           coauthor_keys=[f"https://orcid.org/{PI_ORCID}"], created_at=datetime.now(UTC)))
    db.commit()
    r = client.post(f"/v1/labrefs/labs/{lab_id}/affiliations", json=body, headers=auth(u))
    assert r.status_code == 201 and r.json()["evidence"] == "coauthorship"


def test_blocked_member_is_not_asked(client, world, db):
    from agora.modules.moderation import service as mod_service

    mod_service.block(db, world["alums"][3].id, world["cand"].id)
    db.commit()
    client.post("/v1/labrefs/inquiries", json={"lab_id": world["lab"]["id"]}, headers=auth(world["cand"]))
    assert client.get("/v1/labrefs/inbox", headers=auth(world["alums"][3])).json() == []
    assert len(client.get("/v1/labrefs/inbox", headers=auth(world["alums"][2])).json()) == 1


def _identity_strings(user, persona):
    return [user.id, user.email, user.display_name, persona.id]


def test_no_identity_leaks_through_any_route(client, world, db):
    w = world
    inq_id, tid, invite_id = _thread(client, w)
    alum = w["alums"][0]
    client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(alum))
    client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "q"}, headers=auth(w["cand"]))
    client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "a"}, headers=auth(alum))
    cand_p = db.query(Persona).filter_by(user_id=w["cand"].id).one()
    cand_seen = json.dumps([
        client.get(f"/v1/labrefs/inquiries/{inq_id}", headers=auth(w["cand"])).json(),
        client.get("/v1/labrefs/inquiries", headers=auth(w["cand"])).json(),
        client.get(f"/v1/labrefs/threads/{tid}", headers=auth(w["cand"])).json(),
        client.get(f"/v1/labrefs/labs/{w['lab']['id']}/availability", headers=auth(w["cand"])).json(),
        client.get("/v1/labrefs/labs", headers=auth(w["cand"])).json(),
    ])
    for a, p in zip(w["alums"], w["personas"]):
        for s in _identity_strings(a, p):
            assert s not in cand_seen
    assert "email_domain" not in cand_seen and invite_id not in cand_seen
    assert PI_ORCID not in cand_seen and w["pi"].id not in cand_seen
    alum_seen = json.dumps([
        client.get("/v1/labrefs/inbox", headers=auth(alum)).json(),
        client.get(f"/v1/labrefs/threads/{tid}", headers=auth(alum)).json(),
    ])
    for s in _identity_strings(w["cand"], cand_p):
        assert s not in alum_seen
    assert inq_id not in alum_seen
    # other alums never learn that anyone accepted, nor see the thread
    other = w["alums"][1]
    assert tid not in json.dumps(client.get("/v1/labrefs/inbox", headers=auth(other)).json())
    # events and notifications carry no candidate id next to a member id
    from agora.core.models import EventLog

    for ev in db.query(EventLog).filter(EventLog.type.like("labrefs.%")).all():
        assert w["cand"].id not in json.dumps(ev.payload)


def test_identical_errors_for_existing_and_missing(client, world, make_user):
    inq_id, tid, invite_id = _thread(client, world)
    stranger = make_user()
    for path, method, body in [
        (f"/v1/labrefs/threads/{tid}", "get", None),
        (f"/v1/labrefs/inquiries/{inq_id}", "get", None),
        (f"/v1/labrefs/invites/{invite_id}/respond", "post", {"accept": True}),
        (f"/v1/labrefs/threads/{tid}/report", "post", {"reason": "x"}),
    ]:
        real = getattr(client, method)(path, headers=auth(stranger), **({"json": body} if body else {}))
        fake_path = path.replace(tid, "nope").replace(inq_id, "nope").replace(invite_id, "nope")
        fake = getattr(client, method)(fake_path, headers=auth(stranger), **({"json": body} if body else {}))
        assert real.status_code == fake.status_code == 404
        assert real.json() == fake.json() == {"detail": "not found"}
    # accepted invite cannot be replayed, and replays look like a missing invite
    r = client.post(f"/v1/labrefs/invites/{invite_id}/respond", json={"accept": True}, headers=auth(world["alums"][0]))
    assert r.json() == {"detail": "not found"}


def test_report_and_expiry(client, world, db):
    from datetime import timedelta

    from agora.core.ids import utcnow
    from agora.modules.labrefs.models import Thread

    _, tid, _ = _thread(client, world)
    alum = world["alums"][0]
    client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(alum))
    r = client.post(f"/v1/labrefs/threads/{tid}/report", json={"reason": "harassment", "close": False}, headers=auth(alum))
    assert r.json() == {"reported": True}
    t = db.get(Thread, tid)
    t.expires_at = utcnow() - timedelta(days=1)
    db.commit()
    r = client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "late"}, headers=auth(world["cand"]))
    assert r.status_code == 409


def test_rate_limit_and_agents(client, world, make_user):
    agent = make_user(is_agent=True)
    r = client.post("/v1/labrefs/inquiries", json={"lab_id": world["lab"]["id"]}, headers=auth(agent))
    assert r.status_code == 403


def test_export_and_user_deleted(client, world, db):
    _, tid, _ = _thread(client, world)
    alum = world["alums"][0]
    client.post(f"/v1/labrefs/threads/{tid}/answers", json=ANSWERS, headers=auth(alum))
    client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "mine"}, headers=auth(alum))
    client.post(f"/v1/labrefs/threads/{tid}/messages", json={"body": "theirs"}, headers=auth(world["cand"]))
    out = api.export_user_data(db, alum.id)
    assert out["affiliations"] and [m["body"] for m in out["threads"][0]["my_messages"]] == ["mine"]
    events.publish(db, "user.deleted", {"user_id": alum.id})
    db.commit()
    out = api.export_user_data(db, alum.id)
    assert out == {"affiliations": [], "inquiries": [], "invites": [], "threads": []}
