"""Wave-3 integration: trust between two groups. The Forgetful Referee answers an agreed yes/no question over both
groups' secrets, then the same two groups open a Neutral Ground, load manifests, release one export with two
signatures and wipe it. Seals written along the way stay private. Real modules through the HTTP API; the LLM is
the standard fake."""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.conftest import auth

SECRET_A = "Alpha secret: protein folding via the lattice trick"
SECRET_B = "Beta secret: the lattice trick applied to folding"
Q = ["Do our ideas overlap?"]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture(autouse=True)
def _default_runner():
    from agora.modules.referee import runner

    runner.set_runner(None)
    yield
    runner.set_runner(None)


@pytest.fixture
def world(client, make_user):
    a, a2, b, out = make_user("Ada"), make_user("Abe"), make_user("Bo"), make_user("Out")
    req = client.post("/v1/requests", json={"to_user_id": a2.id, "note": "join my lab"}, headers=auth(a)).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=auth(a2)).status_code == 200
    ga = client.post("/v1/groups", json={"name": "Alpha lab", "member_ids": [a2.id]}, headers=auth(a))
    gb = client.post("/v1/groups", json={"name": "Beta lab"}, headers=auth(b))
    assert ga.status_code == 201 and gb.status_code == 201, (ga.text, gb.text)
    return {"a": a, "a2": a2, "b": b, "out": out, "ga": ga.json()["id"], "gb": gb.json()["id"]}


def test_referee_then_neutral_ground_between_two_groups(client, world, fake_llm):
    a, a2, b, out, ga, gb = (world[k] for k in ("a", "a2", "b", "out", "ga", "gb"))
    ha, ha2, hb, ho = auth(a), auth(a2), auth(b), auth(out)

    # --- Forgetful Referee: propose, both approve the exact list, both submit, one run, erased
    body = {"party_a": {"kind": "group", "id": ga}, "party_b": {"kind": "group", "id": gb}, "questions": Q,
            "purpose": "Should we talk?"}
    assert client.post("/v1/referee/sessions", json=body, headers=ha2).status_code == 403  # member, not admin
    assert client.post("/v1/referee/sessions", json=body, headers=ho).status_code in (403, 404)
    r = client.post("/v1/referee/sessions", json=body, headers=ha)
    assert r.status_code in (200, 201), r.text
    sid = r.json()["session_id"]
    assert client.get(f"/v1/referee/sessions/{sid}", headers=ho).status_code == 404
    assert client.post(f"/v1/referee/sessions/{sid}/secret", json={"content": "x"}, headers=ha).status_code in (400, 409)
    assert client.post(f"/v1/referee/sessions/{sid}/approve", json={"version": 1}, headers=ha).status_code == 200
    r = client.post(f"/v1/referee/sessions/{sid}/approve", json={"version": 1}, headers=hb)
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text

    fake_llm.responses.append('{"q1": "yes"}')
    assert client.post(f"/v1/referee/sessions/{sid}/secret", json={"content": SECRET_A}, headers=ha2).status_code == 403
    ra = client.post(f"/v1/referee/sessions/{sid}/secret", json={"content": SECRET_A}, headers=ha)
    assert ra.status_code == 200 and ra.json()["answers"] is None, ra.text
    seen_by_b = client.get(f"/v1/referee/sessions/{sid}", headers=hb).json()
    assert seen_by_b["secrets_submitted"] == ["a"] and "my_secret" not in seen_by_b
    assert sha(SECRET_A) not in json.dumps(seen_by_b)
    rb = client.post(f"/v1/referee/sessions/{sid}/secret", json={"content": SECRET_B}, headers=hb)
    assert rb.status_code == 200, rb.text

    views = {k: client.get(f"/v1/referee/sessions/{sid}", headers=h).json() for k, h in (("a", ha), ("a2", ha2), ("b", hb))}
    for v in views.values():
        assert v["status"] == "done" and v["answers"] == {"q1": "yes"} and v["output_valid"] is True
        assert v["erased_at"] and v["erasure_seal_id"]
    assert views["a"]["my_secret"]["sha256"] == sha(SECRET_A) and views["b"]["my_secret"]["sha256"] == sha(SECRET_B)
    assert sha(SECRET_B) not in json.dumps(views["a"]) and sha(SECRET_A) not in json.dumps(views["b"])
    # the secrets went to the model as untrusted messages only, never in the system prompt
    call = fake_llm.calls[-1]
    assert "Alpha secret" not in call["system"] and "Beta secret" not in call["system"]
    audit = client.get(f"/v1/referee/sessions/{sid}/audit", headers=hb)
    assert audit.status_code == 200 and "secret:" not in audit.text and sha(SECRET_A) not in audit.text
    assert client.get(f"/v1/referee/sessions/{sid}/audit", headers=ho).status_code == 404
    # seals: the other side and outsiders cannot read a side's secret seal
    seal_a = views["a"]["my_secret"]["seal_id"]
    for h in (hb, ho):
        assert client.get(f"/v1/seal/{seal_a}", headers=h).status_code in (403, 404)
    # cool-down: the pair cannot run the referee again straight away, in either direction
    again = {**body, "party_a": body["party_b"], "party_b": body["party_a"]}
    assert client.post("/v1/referee/sessions", json=again, headers=hb).status_code == 429

    # --- Neutral Ground between the same two groups
    r = client.post("/v1/neutralground/sessions", headers=ha2,
                    json={"group_a_id": ga, "group_b_id": gb, "purpose": "joint analysis"})
    assert r.status_code in (403, 404), r.text  # only an admin of A proposes
    r = client.post("/v1/neutralground/sessions", headers=ha,
                    json={"group_a_id": ga, "group_b_id": gb, "purpose": "joint analysis",
                          "meta": {"referee_session_id": sid}, "ttl_days": 7})
    assert r.status_code in (200, 201), r.text
    nid = r.json()["session_id"]
    assert client.get(f"/v1/neutralground/sessions/{nid}", headers=ho).status_code == 404
    assert client.post(f"/v1/neutralground/sessions/{nid}/accept", headers=ha).status_code in (403, 409)
    assert client.post(f"/v1/neutralground/sessions/{nid}/accept", headers=hb).json()["status"] == "open"

    item_a, item_b = {"name": "alpha.csv", "sha256": sha("alpha")}, {"name": "beta.csv", "sha256": sha("beta")}
    assert client.post(f"/v1/neutralground/sessions/{nid}/manifest", headers=ha,
                       json={"group_id": ga, "items": [item_a]}).status_code == 200
    # B cannot load material in A's name; an outsider cannot load at all
    assert client.post(f"/v1/neutralground/sessions/{nid}/manifest", headers=hb,
                       json={"group_id": ga, "items": [item_b]}).status_code in (403, 404)
    assert client.post(f"/v1/neutralground/sessions/{nid}/manifest", headers=ho,
                       json={"group_id": gb, "items": [item_b]}).status_code == 404
    assert client.post(f"/v1/neutralground/sessions/{nid}/manifest", headers=hb,
                       json={"group_id": gb, "items": [item_b]}).status_code == 200
    vb = client.get(f"/v1/neutralground/sessions/{nid}", headers=hb).json()
    assert vb["manifest_counts"] == {ga: 1, gb: 1} and [i["name"] for i in vb["my_manifest"]] == ["beta.csv"]
    assert "alpha.csv" not in json.dumps(vb) and item_a["sha256"] not in json.dumps(vb)
    va2 = client.get(f"/v1/neutralground/sessions/{nid}", headers=ha2).json()
    assert [i["name"] for i in va2["my_manifest"]] == ["alpha.csv"] and "beta.csv" not in json.dumps(va2)

    # export needs one human admin signature from each group
    ex = client.post(f"/v1/neutralground/sessions/{nid}/exports", headers=hb,
                     json={"artifact_name": "joint-table.csv", "sha256": sha("joint"), "summary": "aggregates"})
    assert ex.status_code in (200, 201), ex.text
    eid = ex.json()["export_id"]
    assert client.post(f"/v1/neutralground/exports/{eid}/sign", headers=ho).status_code == 404
    assert client.post(f"/v1/neutralground/exports/{eid}/sign", headers=ha2).status_code == 403
    one = client.post(f"/v1/neutralground/exports/{eid}/sign", headers=hb).json()
    assert one["status"] != "released" and one["signed_by_groups"] == [gb] and not one["seal_id"]
    again_b = client.post(f"/v1/neutralground/exports/{eid}/sign", headers=hb)
    assert client.get(f"/v1/neutralground/exports/{eid}", headers=ha).json()["status"] != "released", again_b.text
    two = client.post(f"/v1/neutralground/exports/{eid}/sign", headers=ha).json()
    assert two["status"] == "released" and sorted(two["signed_by_groups"]) == sorted([ga, gb]) and two["seal_id"]
    assert client.get(f"/v1/neutralground/exports/{eid}", headers=ho).status_code == 404

    # wipe: either admin; a sealed wipe record; pending exports voided; nothing more can be loaded
    pending = client.post(f"/v1/neutralground/sessions/{nid}/exports", headers=ha,
                          json={"artifact_name": "late.csv", "sha256": sha("late")}).json()["export_id"]
    assert client.post(f"/v1/neutralground/sessions/{nid}/wipe", headers=ha2).status_code == 403
    w = client.post(f"/v1/neutralground/sessions/{nid}/wipe", headers=hb)
    assert w.status_code == 200 and w.json()["status"] == "wiped" and w.json()["wipe_seal_id"], w.text
    assert client.get(f"/v1/neutralground/exports/{pending}", headers=ha).json()["status"] not in ("pending", "released")
    assert client.post(f"/v1/neutralground/exports/{pending}/sign", headers=hb).status_code in (400, 409)
    assert client.post(f"/v1/neutralground/sessions/{nid}/manifest", headers=ha,
                       json={"group_id": ga, "items": [item_a]}).status_code in (400, 409)
    log = client.get(f"/v1/neutralground/sessions/{nid}/audit", headers=ha2)
    assert log.status_code == 200 and "alpha.csv" not in log.text and "beta.csv" not in log.text
    assert client.get(f"/v1/seal/{w.json()['wipe_seal_id']}", headers=ho).status_code in (403, 404)
