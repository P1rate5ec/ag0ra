from agora.core.groups import create_group
from agora.modules.houseexam import service as he_service
from agora.modules.houseexam.runners import FakeRunner
from tests.conftest import auth

SPEC = {"method": "lora", "base_model": "open-8b", "params_b": 8, "train_tokens_m": 20}
H = "b" * 64


def _setup(db, make_user, client):
    admin, expert, member, out = make_user("Admin"), make_user("Expert"), make_user("Member"), make_user("Out")
    g = create_group(db, "BioLab", member.id)
    db.commit()
    lab = client.post("/v1/ftlabs/labs", json={"name": "Structural biology lab", "field": "Structural Biology",
                                               "capacity": 1}, headers=auth(admin, "admin")).json()
    assert client.post(f"/v1/ftlabs/labs/{lab['id']}/staff", json={"user_id": expert.id},
                       headers=auth(admin, "admin")).status_code == 200
    assert client.post("/v1/ftlabs/labs", json={"name": "x", "field": "y"}, headers=auth(member)).status_code == 403
    exam = client.post("/v1/houseexam/exams", json={"group_id": g.id, "title": "Acceptance"}, headers=auth(member)).json()
    client.post(f"/v1/houseexam/exams/{exam['id']}/items", json={"question": "2+2", "reference": "4", "kind": "numeric"},
                headers=auth(member))
    it = client.get(f"/v1/houseexam/exams/{exam['id']}/items", headers=auth(member)).json()[0]
    client.post(f"/v1/houseexam/exams/{exam['id']}/items/{it['id']}/review", json={"approve": True}, headers=auth(member))
    return admin, expert, member, out, g, lab, exam


def _run(client, member, exam, answer):
    he_service.set_runner_override("fake", FakeRunner(default=answer))
    try:
        return client.post(f"/v1/houseexam/exams/{exam['id']}/runs", json={"provider": "fake", "consent_providers": ["fake"]},
                           headers=auth(member)).json()
    finally:
        he_service.set_runner_override("fake", None)


def test_engagement_lifecycle(db, make_user, client):
    _admin, expert, member, out, g, lab, exam = _setup(db, make_user, client)
    staff = auth(expert, "ftlab_staff")
    e = client.post(f"/v1/ftlabs/labs/{lab['id']}/engagements", json={"group_id": g.id, "goal": "Better cryo-EM QA",
                    "base_model": "open-8b"}, headers=auth(member)).json()
    assert e["training_location"] == "group_workspace"
    eid = e["id"]
    assert client.get(f"/v1/ftlabs/engagements/{eid}", headers=auth(out)).status_code == 404
    assert client.post(f"/v1/ftlabs/engagements/{eid}/scope", json={"acceptance_exam_id": exam["id"],
                       "acceptance_threshold": 0.9}, headers=auth(expert)).status_code == 404  # no staff role: not visible
    r = client.post(f"/v1/ftlabs/engagements/{eid}/scope", json={"acceptance_exam_id": exam["id"], "acceptance_threshold": 0.9,
                    "milestones": [{"title": "data audit"}], "price_minor": 100000}, headers=staff)
    assert r.status_code == 200 and r.json()["status"] == "scoped"
    assert client.post(f"/v1/ftlabs/engagements/{eid}/jobs", json={"spec": SPEC}, headers=staff).status_code == 409
    r = client.post(f"/v1/ftlabs/engagements/{eid}/agree", headers=auth(member)).json()
    assert r["status"] == "agreed" and r["deal_id"]
    assert client.post(f"/v1/ftlabs/engagements/{eid}/sources", json={"descriptor": {"name": "maps", "rows": "x"},
                       "licence": "own-work", "consent_basis": "ours"}, headers=auth(member)).status_code == 400
    assert client.post(f"/v1/ftlabs/engagements/{eid}/sources", json={"descriptor": {"name": "maps", "kind": "cryo-em"},
                       "licence": "own-work", "consent_basis": "lab-generated"}, headers=auth(member)).status_code == 200
    j = client.post(f"/v1/ftlabs/engagements/{eid}/jobs", json={"spec": SPEC}, headers=staff).json()
    assert j["estimate"]["gpu_hours"] > 0 and j["status"] == "queued"
    assert client.post(f"/v1/ftlabs/engagements/{eid}/cards", json={"kind": "model", "content": {"intended_use": "QA"}},
                       headers=staff).json()["version"] == 1
    assert client.post(f"/v1/ftlabs/engagements/{eid}/handover", json={"weights_sha256": H},
                       headers=auth(member)).status_code == 409
    bad = _run(client, member, exam, "5")
    assert client.post(f"/v1/ftlabs/engagements/{eid}/evals", json={"run_id": bad["id"]}, headers=staff).json()["passed"] is False
    good = _run(client, member, exam, "4")
    assert client.post(f"/v1/ftlabs/engagements/{eid}/evals", json={"run_id": good["id"]}, headers=staff).json()["passed"]
    h = client.post(f"/v1/ftlabs/engagements/{eid}/handover", json={"weights_sha256": H}, headers=auth(member))
    assert h.status_code == 200, h.text
    assert h.json()["ip_title_id"]
    assert client.get(f"/v1/ftlabs/engagements/{eid}", headers=auth(member)).json()["status"] == "handed_over"


def test_capacity_and_export(db, make_user, client):
    from agora.core import events
    from agora.modules.ftlabs import api

    _admin, expert, member, _out, g, lab, exam = _setup(db, make_user, client)
    staff = auth(expert, "ftlab_staff")
    ids = [client.post(f"/v1/ftlabs/labs/{lab['id']}/engagements", json={"group_id": g.id, "goal": "g", "base_model": "m"},
                       headers=auth(member)).json()["id"] for _ in range(2)]
    body = {"acceptance_exam_id": exam["id"], "acceptance_threshold": 0.5}
    assert client.post(f"/v1/ftlabs/engagements/{ids[0]}/scope", json=body, headers=staff).status_code == 200
    assert client.post(f"/v1/ftlabs/engagements/{ids[1]}/scope", json=body, headers=staff).status_code == 409
    assert api.export_user_data(db, member.id)["engagements"]
    events.publish(db, "user.deleted", {"user_id": member.id})
    db.flush()
    assert api.export_user_data(db, member.id)["engagements"] == []
