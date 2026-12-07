"""Wave-3b integration: the publishing chain. A Paper Room's group signs a collaboration agreement, logs
contributions in the ledger, takes the CRediT author list into a manuscript, posts a preprint (fake Zenodo), gets an
open review, and The Making Of builds its timeline from all of it and posts the approved story to the feed.
Real modules through the HTTP API; the paper resolver and the Zenodo/ORCID/DOI clients are each module's own fakes."""
from __future__ import annotations

import json

import pytest

from tests.conftest import auth

META = {"title": "Attention Is All You Need", "abstract": "We propose the Transformer.", "authors": ["A. Vaswani"],
        "year": 2017, "doi": "10.5555/attn", "arxiv_id": "1706.03762"}
SUBJECT = "replication-paper"


@pytest.fixture(autouse=True)
def _fakes():
    from agora.modules.paperrooms import resolver
    from agora.modules.publishing import clients

    z, o, d = clients.FakeZenodo(), clients.FakeOrcid(), clients.FakeDoi()
    clients.set_clients(zenodo=z, orcid=o, doi=d)
    resolver.set_resolver(resolver.FakePaperResolver({"10.5555/attn": META}))
    yield type("C", (), {"zenodo": z, "orcid": o, "doi": d})
    clients.set_clients()
    resolver.set_resolver(None)


def _contribute(client, user, gid: str, kind: str, text: str) -> dict:
    r = client.post("/v1/ledger/contributions", headers=auth(user),
                    json={"group_id": gid, "subject_id": SUBJECT, "kind": kind, "description": text})
    assert r.status_code == 201, r.text
    return r.json()


def test_paper_room_to_ledger_to_preprint_to_review_to_making_of(client, make_user, fake_llm, social, _fakes):
    ada, alan = make_user("Ada Lovelace", orcid="0000-0002-1825-0097"), make_user("Alan Turing")
    rev, out = make_user("Rev Iewer"), make_user("Outsider")
    ha, hb, hr, ho = auth(ada), auth(alan), auth(rev), auth(out)

    # paper room: Ada opens it, Alan can join only once they are connected
    fake_llm.responder = lambda s, m: json.dumps({"summary": "A summary.", "questions": ["Q1?", "Q2?", "Q3?"]})
    room = client.post("/v1/paperrooms", json={"identifier": "doi:10.5555/attn"}, headers=ha)
    assert room.status_code == 200 and room.json()["created"], room.text
    room, gid = room.json(), room.json()["group_id"]
    assert client.post(f"/v1/paperrooms/{room['id']}/join", headers=hb).status_code == 404
    req = client.post("/v1/requests", json={"to_user_id": ada.id, "note": "Replicate it together?"}, headers=hb).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=ha).status_code == 200
    assert client.post(f"/v1/paperrooms/{room['id']}/join", headers=hb).status_code == 200
    assert client.get(f"/v1/paperrooms/{room['id']}", headers=hb).status_code == 200
    assert client.get(f"/v1/paperrooms/{room['id']}", headers=ho).status_code == 404

    # collaboration agreement in the room's group: active only when both humans signed
    ag = client.post("/v1/ledger/agreements", headers=ha, json={"group_id": gid, "authorship_order": [alan.id, ada.id]})
    assert ag.status_code == 201, ag.text
    aid = ag.json()["id"]
    assert client.post(f"/v1/ledger/agreements/{aid}/propose", headers=ha).status_code == 200
    assert client.post(f"/v1/ledger/agreements/{aid}/sign", headers=ho, json={}).status_code == 403
    assert client.post(f"/v1/ledger/agreements/{aid}/sign", headers=ha, json={}).json()["activated"] is False
    assert client.post(f"/v1/ledger/agreements/{aid}/sign", headers=hb, json={}).json()["activated"] is True
    assert client.get(f"/v1/ledger/agreements/{aid}", headers=hb).json()["status"] == "active"

    # contribution ledger -> CRediT statement in the agreed author order; a disputed entry is left out
    idea = _contribute(client, ada, gid, "idea", "proposed replicating the attention ablation")
    _contribute(client, ada, gid, "writing", "wrote the first draft")
    _contribute(client, alan, gid, "code", "wrote the training pipeline")
    bogus = _contribute(client, alan, gid, "funding", "paid for everything")
    assert client.post("/v1/ledger/contributions", headers=ho,
                       json={"group_id": gid, "subject_id": SUBJECT, "kind": "data"}).status_code == 403
    assert client.post(f"/v1/ledger/contributions/{idea['id']}/review", headers=hb, json={"verdict": "confirm"}).status_code == 201
    assert client.post(f"/v1/ledger/contributions/{bogus['id']}/review", headers=ha,
                       json={"verdict": "dispute", "note": "there was no funding"}).status_code == 201
    credit = client.get(f"/v1/ledger/groups/{gid}/credit/{SUBJECT}", headers=ha).json()
    assert [a["name"] for a in credit["authors"]] == ["Alan Turing", "Ada Lovelace"]
    assert "Funding acquisition" not in credit["roles"]

    # manuscript: authors and roles come from the ledger; no deposit before every author confirmed
    ms = client.post("/v1/publishing/manuscripts", headers=ha, json={
        "group_id": gid, "title": "Replicating the ablation", "abstract": "We replicate it.", "content": "# v1\nbody",
        "keywords": ["attention"], "ledger_subject_id": SUBJECT})
    assert ms.status_code == 201, ms.text
    mid = ms.json()["id"]
    assert client.get(f"/v1/publishing/manuscripts/{mid}", headers=ho).status_code in (403, 404)
    authors = client.post(f"/v1/publishing/manuscripts/{mid}/authors/sync", headers=ha, json={}).json()
    assert [a["user_id"] for a in authors] == [alan.id, ada.id]
    assert any("Software" in a["roles"] for a in authors if a["user_id"] == alan.id)
    assert not any("Funding acquisition" in a["roles"] for a in authors)
    assert client.post(f"/v1/publishing/manuscripts/{mid}/ready", headers=ha).status_code == 200
    assert client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=ha, json={"orcid_consent": True}).status_code == 200
    assert client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=ha, json={}).status_code == 403
    assert _fakes.zenodo.depositions == {}
    assert client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=hb, json={}).status_code == 200
    n_feed = len(social.statuses)
    dep = client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=ha, json={"target": "zenodo"})
    assert dep.status_code == 201 and dep.json()["doi"].startswith("10.5072/"), dep.text
    doi = dep.json()["doi"]
    assert len(_fakes.zenodo.depositions) == 1 and len(social.statuses) == n_feed + 1
    m = client.get(f"/v1/publishing/manuscripts/{mid}", headers=hb).json()
    assert m["status"] == "preprint_posted" and m["doi"] == doi

    # open review: authors and their group are conflicted, an outside reviewer is not
    assert client.post(f"/v1/publishing/manuscripts/{mid}/invitations", headers=ha,
                       json={"reviewer_id": alan.id}).status_code in (400, 403, 409)
    inv = client.post(f"/v1/publishing/manuscripts/{mid}/invitations", headers=ha, json={"reviewer_id": rev.id})
    assert inv.status_code == 201, inv.text
    iid = inv.json()["id"]
    assert [i["id"] for i in client.get("/v1/publishing/invitations/mine", headers=hr).json()] == [iid]
    assert client.post(f"/v1/publishing/invitations/{iid}/respond", headers=ho, json={"accept": True}).status_code in (403, 404)
    assert client.post(f"/v1/publishing/invitations/{iid}/respond", headers=hr, json={"accept": True}).status_code == 200
    assert client.get(f"/v1/publishing/invitations/{iid}/manuscript", headers=hr).status_code == 200
    review = client.post(f"/v1/publishing/invitations/{iid}/review", headers=hr, json={
        "recommendation": "minor", "summary": "Careful replication.", "strengths": "Open code.", "weaknesses": "One seed."})
    assert review.status_code == 201, review.text
    reviews = client.get(f"/v1/publishing/manuscripts/{mid}/reviews", headers=ha).json()
    assert len(reviews) == 1 and reviews[0]["recommendation"] == "minor" and reviews[0]["doi"]
    assert client.post(f"/v1/publishing/reviews/{reviews[0]['id']}/responses", headers=hb,
                       json={"text": "We added four more seeds."}).status_code == 201
    assert client.post(f"/v1/publishing/manuscripts/{mid}/close-round", headers=ha).status_code == 200
    assert client.get(f"/v1/publishing/manuscripts/{mid}", headers=ha).json()["status"] == "reviewed"
    badges = client.get(f"/v1/publishing/manuscripts/{mid}/badges", headers=ha).json()
    assert "peer_reviewed" in str(badges)

    # the making of: timeline is built from publishing + ledger facts; the disputed entry and reviewer identity stay out
    fake_llm.responder = None
    fake_llm.responses = ["not json at all"]
    st = client.post("/v1/makingof/stories", headers=ha, json={"group_id": gid, "manuscript_id": mid})
    assert st.status_code == 201, st.text
    story = st.json()
    kinds = {i["kind"] for i in story["timeline"]}
    assert {"manuscript_version", "seal", "contribution", "preprint"} <= kinds, kinds
    blob = json.dumps(story)
    assert "wrote the training pipeline" in blob and doi in blob
    assert "paid for everything" not in blob
    assert rev.id not in blob and "Rev Iewer" not in blob
    assert story["draft_source"] == "template" and len(story["claims"]) == len(story["timeline"])
    assert set(story["required_approvers"]) == {ada.id, alan.id}
    sid = story["id"]
    assert client.get(f"/v1/makingof/stories/{sid}", headers=hr).status_code == 404
    assert client.post(f"/v1/makingof/stories/{sid}/approve", headers=ha).status_code == 200
    assert client.post(f"/v1/makingof/stories/{sid}/publish", headers=ha).status_code == 409  # Alan has not approved
    assert client.post(f"/v1/makingof/stories/{sid}/approve", headers=hb).status_code == 200
    n_feed = len(social.statuses)
    pub = client.post(f"/v1/makingof/stories/{sid}/publish", headers=ha)
    assert pub.status_code == 200 and pub.json()["status"] == "published", pub.text
    assert len(social.statuses) > n_feed and "AI" in social.statuses[-1]["text"]
