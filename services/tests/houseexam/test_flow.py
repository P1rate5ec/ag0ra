import json

import httpx
from sqlalchemy import select

from agora.core.groups import create_group
from agora.modules.houseexam import service
from agora.modules.houseexam.models import ExamBlob
from agora.modules.houseexam.runners import EndpointRunner, FakeRunner
from tests.conftest import auth


def _setup(db, make_user, client):
    a, b, out = make_user("A"), make_user("B"), make_user("Out")
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    r = client.post("/v1/houseexam/exams", json={"group_id": g.id, "title": "Our exam",
                                                 "approved_providers": ["fake", "builtin:standard"]}, headers=auth(a))
    assert r.status_code == 200, r.text
    return a, b, out, g, r.json()


def test_items_encrypted_and_membership(db, make_user, client):
    _a, b, out, _g, exam = _setup(db, make_user, client)
    r = client.post(f"/v1/houseexam/exams/{exam['id']}/items",
                    json={"question": "Capital of France?", "reference": "Paris", "kind": "exact"}, headers=auth(b))
    assert r.status_code == 200 and r.json()["status"] == "draft"
    blob = db.execute(select(ExamBlob)).scalars().first()
    assert b"Paris" not in blob.ciphertext
    assert client.get(f"/v1/houseexam/exams/{exam['id']}/items", headers=auth(out)).status_code == 403
    assert client.get(f"/v1/houseexam/exams/{exam['id']}", headers=auth(out)).status_code == 403


def test_draft_review_run_compare(db, make_user, client, fake_llm):
    a, b, _out, _g, exam = _setup(db, make_user, client)
    eid = exam["id"]
    drafts = [{"question": f"What is {i}+{i}?", "reference": str(2 * i), "kind": "numeric", "tolerance": 0}
              for i in range(6)]
    fake_llm.responses.append(json.dumps(drafts))
    r = client.post(f"/v1/houseexam/exams/{eid}/draft", json={"material": [{"kind": "qa", "text": "sums"}]},
                    headers=auth(a))
    assert r.status_code == 200 and len(r.json()) == 5
    assert all(i["drafted_by_ai"] and i["status"] == "draft" for i in r.json())
    # the untrusted material went into messages, not the system prompt
    assert "sums" not in fake_llm.calls[-1]["system"]
    agent = make_user("Bot", is_agent=True)
    for it in r.json():
        assert client.post(f"/v1/houseexam/exams/{eid}/items/{it['id']}/review", json={"approve": True},
                           headers=auth(agent)).status_code == 403
        assert client.post(f"/v1/houseexam/exams/{eid}/items/{it['id']}/review", json={"approve": True},
                           headers=auth(b)).status_code == 200
    k = client.post(f"/v1/houseexam/exams/{eid}/keep", json={"question": "Q?", "answer": "wrong", "correct": False,
                                                             "correction": "right"}, headers=auth(a))
    assert k.json()["status"] == "approved"
    service._judge_override.append(lambda item, out: 1.0 if "right" in out else 0.0)
    try:
        def smart(q):
            if "Q?" in q:
                return "right"
            n = int(q.split("What is ")[1].split("+")[0])
            return str(2 * n)
        service.set_runner_override("fake", FakeRunner(default="0", label="old"))
        bad = client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "fake", "consent_providers": ["fake"]},
                          headers=auth(a)).json()
        service.set_runner_override("fake", FakeRunner(responder=smart, label="new"))
        good = client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "fake", "consent_providers": ["fake"]},
                           headers=auth(a)).json()
    finally:
        service._judge_override.clear()
        service.set_runner_override("fake", None)
    assert good["score"] == 1.0 and bad["score"] < 0.3
    cmp = client.get(f"/v1/houseexam/exams/{eid}/compare", params={"current": bad["id"], "candidate": good["id"]},
                     headers=auth(b)).json()
    assert cmp["verdict"] == "switch" and len(cmp["changed"]) >= 5


def test_contamination_guard_and_canary(db, make_user, client):
    a, _b, _out, _g, exam = _setup(db, make_user, client)
    eid = exam["id"]
    client.post(f"/v1/houseexam/exams/{eid}/keep", json={"question": "Q", "answer": "A", "correct": True}, headers=auth(a))
    r = client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "builtin:deep", "consent_providers": ["builtin:deep"]},
                    headers=auth(a))
    assert r.status_code == 403
    r = client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "fake", "consent_providers": []}, headers=auth(a))
    assert r.status_code == 403
    leaky = FakeRunner(responder=lambda q: q)  # echoes, including the canary
    service.set_runner_override("fake", leaky)
    try:
        r = client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "fake", "consent_providers": ["fake"]},
                        headers=auth(a))
    finally:
        service.set_runner_override("fake", None)
    assert r.json()["canary_leak"] is True
    assert exam["canary"] in leaky.seen[0]


def test_builtin_runner_and_endpoint_runner(db, make_user, client, fake_llm):
    a, b, _out, _g, exam = _setup(db, make_user, client)
    eid = exam["id"]
    client.post(f"/v1/houseexam/exams/{eid}/items", json={"question": "2+2", "reference": "4", "kind": "numeric"},
                headers=auth(a))
    items = client.get(f"/v1/houseexam/exams/{eid}/items", headers=auth(a)).json()
    client.post(f"/v1/houseexam/exams/{eid}/items/{items[0]['id']}/review", json={"approve": True}, headers=auth(b))
    fake_llm.responses.append("4")
    r = client.post(f"/v1/houseexam/exams/{eid}/runs",
                    json={"provider": "builtin:standard", "consent_providers": ["builtin:standard"]}, headers=auth(a))
    assert r.status_code == 200, r.text
    assert r.json()["score"] == 1.0

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(200, json={"choices": [{"message": {"content": "4"}}]})
    er = EndpointRunner("e1", "openai", "http://10.0.0.5:8000", "local-llama", transport=httpx.MockTransport(handler))
    assert er.answer("2+2") == "4"


def test_export_and_delete(db, make_user, client):
    from agora.core import events
    from agora.modules.houseexam import api

    a, _b, _out, _g, exam = _setup(db, make_user, client)
    client.post(f"/v1/houseexam/exams/{exam['id']}/keep", json={"question": "Q", "answer": "A", "correct": True},
                headers=auth(a))
    data = api.export_user_data(db, a.id)
    assert data["exams_created"] and data["items"]
    events.publish(db, "user.deleted", {"user_id": a.id})
    db.flush()
    assert api.export_user_data(db, a.id)["items"] == []


def test_runner_bundle_and_ingest(db, make_user, client):
    a, b, out, _g, exam = _setup(db, make_user, client)
    eid = exam["id"]
    client.post(f"/v1/houseexam/exams/{eid}/keep", json={"question": "Q", "answer": "A", "correct": True}, headers=auth(a))
    bundle = client.get(f"/v1/houseexam/exams/{eid}/runner-bundle", headers=auth(b)).json()
    assert bundle["canary"] == exam["canary"] and bundle["items"][0]["question"] == "Q"
    assert client.get(f"/v1/houseexam/exams/{eid}/runner-bundle", headers=auth(out)).status_code == 403
    r = client.post(f"/v1/houseexam/exams/{eid}/runner-results",
                    json={"model_label": "local-llama", "results": [{"item_id": bundle["items"][0]["id"], "score": 1},
                                                                   {"item_id": "bogus", "score": 1}]}, headers=auth(a))
    assert r.status_code == 200 and r.json()["provider"] == "group_server" and r.json()["score"] == 1.0
