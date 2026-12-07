"""Stand-in (no torch): a backend that reports a result is stored on the job; the fake backend yields an empty result."""
from tests.conftest import auth
from tests.ftlabs.test_flow import SPEC, _setup


class StubBackend:
    def submit(self, location, spec):
        return "stub-1"

    def status(self, ref):
        return "succeeded"

    def result(self, ref):
        return {"status": "succeeded", "metrics": {"improved": True}, "weights_sha256": "c" * 64, "secret_extra": "dropped"}


def _agreed(client, db, make_user):
    _admin, expert, member, _out, g, lab, exam = _setup(db, make_user, client)
    staff = auth(expert, "ftlab_staff")
    eid = client.post(f"/v1/ftlabs/labs/{lab['id']}/engagements", json={"group_id": g.id, "goal": "g", "base_model": "m"},
                      headers=auth(member)).json()["id"]
    client.post(f"/v1/ftlabs/engagements/{eid}/scope", json={"acceptance_exam_id": exam["id"], "acceptance_threshold": 0.9},
                headers=staff)
    client.post(f"/v1/ftlabs/engagements/{eid}/agree", headers=auth(member))
    client.post(f"/v1/ftlabs/engagements/{eid}/sources", json={"descriptor": {"name": "t", "kind": "text"},
                "licence": "own-work", "consent_basis": "ours"}, headers=auth(member))
    return eid, staff


def test_backend_result_is_stored_and_filtered(client, db, make_user):
    from agora.modules.ftlabs import training

    eid, staff = _agreed(client, db, make_user)
    training.set_backend(StubBackend())
    try:
        j = client.post(f"/v1/ftlabs/engagements/{eid}/jobs", json={"spec": SPEC}, headers=staff).json()
    finally:
        training.set_backend(None)
    assert j["status"] == "succeeded" and j["result"] == {"metrics": {"improved": True}, "weights_sha256": "c" * 64}


def test_fake_backend_has_empty_result(client, db, make_user):
    eid, staff = _agreed(client, db, make_user)
    j = client.post(f"/v1/ftlabs/engagements/{eid}/jobs", json={"spec": SPEC}, headers=staff).json()
    assert j["status"] == "queued" and j["result"] == {}
