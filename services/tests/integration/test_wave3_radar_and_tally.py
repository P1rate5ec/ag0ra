"""Wave-3 integration: Race Radar double-blind overlap between two groups (seal-backed reveal by mutual consent),
then "Has Anyone Tried This?" asked across the other groups' private records with a no-names tally.
Real modules through the HTTP API; nothing but the standard fakes."""
from __future__ import annotations

import json

from tests.conftest import auth

DRAFT = ("Sparse mixture of experts routing improves protein structure prediction with equivariant transformers "
         "trained on cryo electron microscopy density maps and evolutionary covariance features")
QUESTION = "Has anyone tried sparse mixture of experts routing for protein structure prediction with transformers?"
TOPICS = ["protein structure prediction", "mixture of experts routing", "equivariant transformers"]


def _group(client, make_user, name: str):
    admin = make_user(f"{name} admin")
    r = client.post("/v1/groups", headers=auth(admin),
                    json={"name": f"{name} protein structure lab", "description": "transformers for protein structure"})
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    r = client.put(f"/v1/tally/groups/{gid}/settings", json={"topics": TOPICS}, headers=auth(admin))
    assert r.status_code == 200, r.text
    return admin, gid


def _register(client, admin, gid: str, text: str, blind: bool):
    from agora.modules.raceradar import client as rc

    return client.post(f"/v1/raceradar/groups/{gid}/fingerprints", headers=auth(admin),
                       json={**rc.fingerprint(text), "categories": ["cs.LG"], "label": "draft", "blind": blind})


def test_radar_overlap_reveal_then_anonymous_tally(client, make_user):
    (a, ga), (b, gb), (c, gc), (d, gd) = (_group(client, make_user, n) for n in ("Alpha", "Beta", "Gamma", "Delta"))
    staff, bot = make_user("Staff"), make_user("AI", is_agent=True)

    # --- Race Radar: A and B opt in to the double-blind check, C registers without opting in
    assert _register(client, b, ga, DRAFT, True).status_code in (403, 404)  # not B's group
    assert _register(client, bot, ga, DRAFT, True).status_code == 403
    for admin, gid, text, blind in ((a, ga, DRAFT, True), (b, gb, DRAFT + " ablation", True), (c, gc, DRAFT, False)):
        r = _register(client, admin, gid, text, blind)
        assert r.status_code == 200, r.text
        assert "vector" not in r.json() and "keyword_hashes" not in r.json() and "score" not in r.text
    assert client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(a)).json() == []  # nothing at submit time
    assert client.post("/v1/raceradar/admin/run-daily", headers=auth(a)).status_code == 403
    assert client.post("/v1/raceradar/admin/run-daily", headers=auth(staff, "admin")).status_code == 200

    ova = client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(a)).json()
    ovb = client.get(f"/v1/raceradar/groups/{gb}/overlaps", headers=auth(b)).json()
    assert len(ova) == 1 and len(ovb) == 1 and ova[0]["id"] == ovb[0]["id"]
    assert gb not in json.dumps(ova) and ga not in json.dumps(ovb) and "score" not in json.dumps(ova)
    assert client.get(f"/v1/raceradar/groups/{gc}/overlaps", headers=auth(c)).json() == []
    assert client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(b)).status_code in (403, 404)
    oid = ova[0]["id"]
    assert client.post(f"/v1/raceradar/groups/{gc}/overlaps/{oid}/consent", json={"agree": True},
                       headers=auth(c)).status_code == 404
    r = client.post(f"/v1/raceradar/groups/{ga}/overlaps/{oid}/consent", json={"agree": True}, headers=auth(a))
    assert r.json()["status"] == "pending" and gb not in r.text  # one consent reveals nothing
    assert gb not in client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(a)).text
    r = client.post(f"/v1/raceradar/groups/{gb}/overlaps/{oid}/consent", json={"agree": True}, headers=auth(b))
    assert r.json()["status"] == "revealed" and r.json()["other_group"]["id"] == ga
    assert gb in client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(a)).text

    # --- Has Anyone Tried This?: A asks; the other groups answer from their Doorman inbox
    assert client.post("/v1/tally/questions", json={"text": QUESTION, "k": 3}, headers=auth(bot)).status_code == 403
    r = client.post("/v1/tally/questions", json={"text": QUESTION, "tags": ["routing"], "k": 3}, headers=auth(a))
    assert r.status_code == 200, r.text
    qid = r.json()["id"]
    assert client.get(f"/v1/tally/questions/{qid}", headers=auth(b)).status_code == 404  # asker only
    assert client.get(f"/v1/tally/groups/{ga}/inbox", headers=auth(a)).json() == []  # never the asker's own group
    assert client.get(f"/v1/tally/groups/{gb}/inbox", headers=auth(c)).status_code in (403, 404)

    answers = {gb: {"choice": "answer", "tried": True, "outcome": "could_not_reproduce", "note": "Diverged after 2 epochs."},
               gc: {"choice": "answer", "tried": True, "outcome": "worked"},
               gd: {"choice": "count"}}
    for i, (admin, gid) in enumerate(((b, gb), (c, gc), (d, gd))):
        inbox = client.get(f"/v1/tally/groups/{gid}/inbox", headers=auth(admin)).json()
        assert len(inbox) == 1 and inbox[0]["question"] == QUESTION
        assert a.id not in json.dumps(inbox) and ga not in json.dumps(inbox)  # the asker stays anonymous
        did = inbox[0]["id"]
        assert client.post(f"/v1/tally/inbox/{did}/respond", json=answers[gid], headers=auth(a)).status_code in (403, 404)
        assert client.post(f"/v1/tally/inbox/{did}/respond", json=answers[gid], headers=auth(bot)).status_code == 403
        before = client.get(f"/v1/tally/questions/{qid}", headers=auth(a)).json()
        assert before["released"] is False and "tried" not in before and "notes" not in before, (i, before)
        assert client.post(f"/v1/tally/inbox/{did}/respond", json=answers[gid], headers=auth(admin)).status_code == 200
        # one decision per group per question
        assert client.post(f"/v1/tally/inbox/{did}/respond", json={"choice": "count"},
                           headers=auth(admin)).status_code in (400, 409)

    t = client.get(f"/v1/tally/questions/{qid}", headers=auth(a)).json()
    assert t["released"] is True and t["responded"] == 3 and t["tried"] == 2 and t["just_counted"] == 1
    assert t["outcomes"]["could_not_reproduce"] == 1 and t["outcomes"]["worked"] == 1
    assert t["notes"] == ["Diverged after 2 epochs."]
    text = json.dumps(t)
    for secret in (gb, gc, gd, b.id, c.id, d.id):
        assert secret not in text  # no group, no person
    assert client.get(f"/v1/tally/questions/{qid}", headers=auth(d)).status_code == 404
