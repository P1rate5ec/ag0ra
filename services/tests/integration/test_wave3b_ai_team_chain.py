"""Wave-3b integration: the AI-team chain. A lab's House Exam says whether to switch models; the same two models
are then ranked per field by Field Verdict (practitioners verified by their imported papers, questions answered through
House Exam's runner, blind votes); and the tool maker recruits labs through Pilot Match, where a block is honoured and
acceptance drafts an escrow deal. Real modules through the HTTP API; model runners are the modules' own fakes."""
from __future__ import annotations

import pytest

from tests.conftest import auth

FIELD = "structural biology"
PILOT = {"title": "Cryo-EM particle picker", "tool_description": "AI tool for particle picking in cryo-EM",
         "field": FIELD, "method": "cryo-EM", "time_needed": "4 hours",
         "offers": {"free_access": True, "coauthorship": False, "payment_minor": 50_000, "support": "email"},
         "data_terms": {"where_data_stays": "lab workspace", "evaluation": "score"}, "target_labs": 2}


@pytest.fixture
def runners():
    """Fake model runners for both modules: 'Alpha' answers well, 'Beta' badly, 'Leaky' has no zero-retention terms."""
    from agora.modules.fieldverdict import service as fv
    from agora.modules.houseexam import service as he
    from agora.modules.houseexam.runners import FakeRunner

    def sums(q: str) -> str:
        return str(2 * int(q.split("What is ")[1].split("+")[0])) if "What is " in q else "great answer"

    made = {"fake:Alpha": FakeRunner(responder=sums, label="Alpha"), "fake:Beta": FakeRunner(default="weak answer", label="Beta"),
            "fake:Leaky": FakeRunner(default="leaky", label="Leaky")}
    for k, r in made.items():
        fv.set_runner_override(k, r)
    yield made, he
    for k in made:
        fv.set_runner_override(k, None)
    he.set_runner_override("fake", None)


def test_house_exam_then_field_verdict_then_pilot_match(client, make_user, monkeypatch, runners):
    made, he = runners
    monkeypatch.setenv("AGORA_FIELDVERDICT_MIN_VOTERS", "2")
    monkeypatch.setenv("AGORA_FIELDVERDICT_MIN_VOTES", "2")
    admin, maker = make_user("Admin"), make_user("Maker")
    p1, p2, p3 = make_user("P1"), make_user("P2"), make_user("P3")
    stranger, vendor_emp = make_user("Stranger"), make_user("V", email="v@alpha.ai")
    adm = auth(admin, "admin")
    # practitioners are verified by the field of their imported papers (integrations is the external-data seam)
    from agora.modules.integrations import api as integ

    verified = {u.id for u in (p1, p2, p3, vendor_emp)}
    monkeypatch.setattr(integ, "works_for", lambda db, uid: [
        {"title": "A structure", "abstract": "", "doi": f"10.1/{uid}", "year": 2024, "topics": [{"name": "cryo-EM", "field": FIELD}],
         "coauthor_keys": []}] if uid in verified else [])

    # --- House Exam: P1's lab builds a private test, both models sit it, the comparison says switch
    req = client.post("/v1/requests", json={"to_user_id": p1.id, "note": "Join your lab?"}, headers=auth(p2)).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=auth(p1)).status_code == 200
    lab = client.post("/v1/groups", json={"name": "CryoLab", "description": "cryo-EM structural biology methods",
                                          "member_ids": [p2.id]}, headers=auth(p1))
    assert lab.status_code in (200, 201), lab.text
    gid = lab.json()["id"]
    exam = client.post("/v1/houseexam/exams", json={"group_id": gid, "title": "Our exam", "approved_providers": ["fake"]},
                       headers=auth(p1))
    assert exam.status_code == 200, exam.text
    eid = exam.json()["id"]
    assert client.get(f"/v1/houseexam/exams/{eid}", headers=auth(stranger)).status_code == 403
    for i in range(1, 7):
        it = client.post(f"/v1/houseexam/exams/{eid}/items", headers=auth(p2),
                         json={"question": f"What is {i}+{i}?", "reference": str(2 * i), "kind": "numeric"})
        assert it.status_code == 200, it.text
        assert client.post(f"/v1/houseexam/exams/{eid}/items/{it.json()['id']}/review", json={"approve": True},
                           headers=auth(p1)).status_code == 200
    run = {"provider": "fake", "consent_providers": ["fake"]}
    # a provider the group did not consent to for this run is refused
    assert client.post(f"/v1/houseexam/exams/{eid}/runs", json={"provider": "fake", "consent_providers": []},
                       headers=auth(p1)).status_code in (400, 403)
    he.set_runner_override("fake", made["fake:Beta"])
    old = client.post(f"/v1/houseexam/exams/{eid}/runs", json=run, headers=auth(p1))
    assert old.status_code == 200, old.text
    he.set_runner_override("fake", made["fake:Alpha"])
    new = client.post(f"/v1/houseexam/exams/{eid}/runs", json=run, headers=auth(p1)).json()
    assert new["score"] == 1.0 and old.json()["score"] == 0.0
    assert "What is" not in str(new)  # per-item scores only, no content
    cmp = client.get(f"/v1/houseexam/exams/{eid}/compare", params={"current": old.json()["id"], "candidate": new["id"]},
                     headers=auth(p2)).json()
    assert cmp["verdict"] == "switch" and len(cmp["changed"]) == 6
    assert client.get(f"/v1/houseexam/exams/{eid}/compare", params={"current": old.json()["id"], "candidate": new["id"]},
                      headers=auth(stranger)).status_code == 403

    # --- Field Verdict: same two models, private questions, answers collected through the House Exam runner
    for label, vendor, dom in (("Alpha", "AlphaAI", "alpha.ai"), ("Beta", "BetaCo", "beta.co")):
        r = client.post("/v1/fieldverdict/admin/models", headers=adm, json={
            "label": label, "vendor": vendor, "vendor_domains": [dom], "provider": f"fake:{label}", "zero_retention": True})
        assert r.status_code == 200, r.text
    client.post("/v1/fieldverdict/admin/models", json={"label": "Leaky", "vendor": "L", "provider": "fake:Leaky"}, headers=adm)
    assert client.post("/v1/fieldverdict/admin/models", json={"label": "X", "vendor": "X", "provider": "fake:X"},
                       headers=auth(p1)).status_code == 403
    assert FIELD in str(client.get("/v1/fieldverdict/me", headers=auth(p1)).json())
    assert client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": "Q?"}, headers=auth(stranger)).status_code == 403
    for i in range(3):
        assert client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": f"secret q {i}"},
                           headers=auth(p1)).status_code == 200
    got = client.post(f"/v1/fieldverdict/admin/fields/{FIELD}/collect", headers=adm)
    assert got.status_code == 200 and got.json() == {"answers_created": 6}, got.text
    assert made["fake:Leaky"].seen == []  # never sent to a provider without zero-retention terms
    assert client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(p1)).status_code == 404  # own questions
    assert client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(vendor_emp)).status_code == 404  # conflict
    assert client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(stranger)).status_code in (403, 404)
    assert client.get(f"/v1/fieldverdict/leaderboard/{FIELD}").json()["published"] is False
    for voter in (p2, p3):
        for _ in range(3):
            m = client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(voter)).json()
            assert "Alpha" not in str(m) and "Beta" not in str(m)  # blind
            choice = "A" if m["answer_a"] == "great answer" else "B"
            assert client.post(f"/v1/fieldverdict/matchups/{m['matchup_id']}/vote", json={"choice": choice},
                               headers=auth(voter)).status_code == 200
    board = client.get(f"/v1/fieldverdict/leaderboard/{FIELD}").json()
    assert board["published"] and board["models"][0]["model"] == "Alpha"
    assert "secret" not in str(board) and p2.id not in str(board)

    # --- Pilot Match: the maker asks for labs; P3's lab blocked the maker and is never invited
    lab2 = client.post("/v1/groups", json={"name": "CryoTwo", "description": "structural biology cryo-EM particle work"},
                       headers=auth(p3)).json()
    for owner, g in ((p1, gid), (p3, lab2["id"])):
        assert client.put(f"/v1/pilotmatch/groups/{g}/optin", json={"enabled": True, "monthly_cap": 2},
                          headers=auth(owner)).status_code == 200
    assert client.put(f"/v1/pilotmatch/groups/{gid}/optin", json={"enabled": True}, headers=auth(p2)).status_code in (403, 404)
    assert client.post(f"/v1/moderation/blocks/{maker.id}", headers=auth(p3)).status_code == 201
    pilot = client.post("/v1/pilotmatch/pilots", json=PILOT, headers=auth(maker)).json()
    pilot = client.post(f"/v1/pilotmatch/pilots/{pilot['id']}/open", headers=auth(maker)).json()
    assert pilot["counts"]["invited"] == 1
    assert "CryoLab" not in str(pilot) and p1.id not in str(pilot)  # anonymous until accepted
    assert client.get("/v1/pilotmatch/inbox", headers=auth(p3)).json() == []
    box = client.get("/v1/pilotmatch/inbox", headers=auth(p1)).json()
    assert len(box) == 1
    inv = box[0]["invite_id"]
    assert client.get(f"/v1/pilotmatch/invites/{inv}", headers=auth(maker)).status_code == 404
    acc = client.post(f"/v1/pilotmatch/invites/{inv}/accept", json={"accept_terms": True}, headers=auth(p1))
    assert acc.status_code == 200 and acc.json()["status"] == "accepted" and acc.json()["agreement"]["sha256"], acc.text
    # the paid pilot is a real draft escrow deal: maker buys, the accepting lab admin sells; nobody else can read it
    deal = client.get(f"/v1/escrow/deals/{acc.json()['escrow_deal_id']}", headers=auth(maker))
    assert deal.status_code == 200, deal.text
    assert deal.json()["buyer_id"] == maker.id and deal.json()["seller_id"] == p1.id and deal.json()["state"] == "draft"
    assert client.get(f"/v1/escrow/deals/{acc.json()['escrow_deal_id']}", headers=auth(p1)).status_code == 200
    assert client.get(f"/v1/escrow/deals/{acc.json()['escrow_deal_id']}", headers=auth(p2)).status_code in (403, 404)
    seen = client.get(f"/v1/pilotmatch/pilots/{pilot['id']}", headers=auth(maker)).json()
    assert "CryoLab" in str(seen) and p1.id not in str(seen["labs"])  # lab name after acceptance, never member ids
