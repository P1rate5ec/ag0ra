"""Wave-3b integration: the round-2 community chain. Front Desk question -> author's answer -> the asker's
thank-you shows as an Assist on the answerer's profile; a Favor Loop whose confirmed legs become Assists; and a
moderation block is honoured by Favor Loops, Over My Shoulder and Assists. Real modules through the HTTP API; only
the paper lookup (an external HTTP API) is faked, the way frontdesk's own tests do it."""
from __future__ import annotations

import pytest

from tests.conftest import auth

DOI = "10.1234/abc.2020"
PAPER = {"title": "Cold plasma sterilisation of seeds", "abstract": "We treat wheat seeds with cold plasma to reduce fungal load.",
         "authors": ["A. Author"], "year": 2020, "doi": DOI, "arxiv_id": None, "url": "https://doi.org/" + DOI}
THANKS = "Told me which centrifuge rotor they used for the lysate, which unblocked my replication after two failed weeks."
LEG_NOTE = "Reviewed my statistics code and found the off-by-one that blocked the whole analysis, saved days."
PAIRS = (("statistics code review python", "stats", "code_review"),
         ("proofreading latex thesis chapter", "latex", "proofreading"),
         ("compute gpu hours training", "gpu", "compute"))


@pytest.fixture
def paper_lookup(monkeypatch):
    from agora.modules.integrations import api as integ

    owner: dict[str, str] = {}
    monkeypatch.setattr(integ, "resolve_paper", lambda ident: dict(PAPER) if "abc" in ident else None)
    monkeypatch.setattr(integ, "works_for", lambda db, uid: [{"doi": DOI}] if owner.get("id") == uid else [])
    return owner


def _item(client, user, kind: str, pair: tuple[str, str, str]) -> dict:
    title, tag, cat = pair
    r = client.post("/v1/favorloops/items", headers=auth(user),
                    json={"kind": kind, "category": cat, "title": title, "description": title, "tags": [tag], "hours": 1})
    assert r.status_code == 200 and r.json()["status"] == "open", r.text
    return r.json()


def _run_loops(client, admin) -> list[str]:
    r = client.post("/v1/favorloops/run", headers=auth(admin, "admin"))
    assert r.status_code == 200, r.text
    return r.json()["loop_ids"]


def test_front_desk_answer_earns_an_assist_on_the_answerers_profile(client, make_user, paper_lookup, fake_llm):
    author, asker, reader = make_user("Dr Author"), make_user("Asker"), make_user("Reader")
    paper_lookup["id"] = author.id
    desk = client.post("/v1/frontdesk/desks", json={"identifier": DOI}, headers=auth(author))
    assert desk.status_code == 201 and desk.json()["status"] == "active", desk.text
    desk = desk.json()

    # nothing in the notes covers it: no LLM call, the question goes to the author
    n_calls = len(fake_llm.calls)
    q = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                    json={"text": "Which centrifuge rotor spun the zebrafish lysate?"})
    assert q.status_code == 200, q.text
    assert q.json()["status"] == "escalated" and len(fake_llm.calls) == n_calls
    qid = q.json()["question_id"]
    waiting = client.get(f"/v1/frontdesk/desks/{desk['id']}/questions", params={"status": "escalated"}, headers=auth(author))
    assert qid in str(waiting.json())
    # a stranger cannot answer for the author
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/questions/{qid}/answer", headers=auth(reader),
                       json={"text": "No idea."}).status_code in (403, 404)
    a = client.post(f"/v1/frontdesk/desks/{desk['id']}/questions/{qid}/answer", headers=auth(author),
                    json={"text": "A Beckman JA-20 rotor.", "save_as_note": True, "publish": True})
    assert a.status_code == 200 and a.json()["status"] == "resolved", a.text
    page = client.get(f"/v1/frontdesk/public/{desk['slug']}").json()
    assert page["top_questions"][0]["answered_by"] == "author"

    # the asker thanks the author; it counts only once the author accepts and shows it
    assert client.get(f"/v1/assists/user/{author.id}", headers=auth(reader)).json()["count"] == 0
    g = client.post("/v1/assists", headers=auth(asker),
                    json={"receiver_id": author.id, "text": THANKS, "context_kind": "paper", "context_id": desk["id"], "link": DOI})
    assert g.status_code == 200, g.text
    aid = g.json()["id"]
    assert client.get(f"/v1/assists/user/{author.id}", headers=auth(reader)).json()["count"] == 0
    assert client.get(f"/v1/assists/{aid}/verify", headers=auth(reader)).status_code == 404  # not public yet
    assert client.post(f"/v1/assists/{aid}/respond", json={"accept": True}, headers=auth(asker)).status_code in (403, 404)
    assert client.post(f"/v1/assists/{aid}/respond", json={"accept": True, "visible": True},
                       headers=auth(author)).status_code == 200
    summary = client.get(f"/v1/assists/user/{author.id}", headers=auth(reader)).json()
    assert summary["count"] == 1 and summary["recent"][0]["id"] == aid
    assert client.get(f"/v1/assists/{aid}/verify", headers=auth(reader)).status_code == 200
    # no self-assist, and not twice for the same pair within a week
    assert client.post("/v1/assists", headers=auth(author), json={"receiver_id": author.id, "text": THANKS}).status_code in (400, 403)
    assert client.post("/v1/assists", headers=auth(asker), json={"receiver_id": author.id, "text": THANKS}).status_code == 409


def test_favor_loop_of_three_completes_and_each_done_leg_is_an_assist(client, make_user):
    a, b, c, admin = make_user("Ada"), make_user("Bo"), make_user("Cy"), make_user("Admin")
    for i, u in enumerate((a, b, c)):
        _item(client, u, "offer", PAIRS[i])
        _item(client, u, "need", PAIRS[(i + 1) % 3])
    assert client.post("/v1/favorloops/run", headers=auth(a)).status_code == 403  # admin only
    ids = _run_loops(client, admin)
    assert len(ids) == 1
    assert _run_loops(client, admin) == []  # items are reserved
    lid = ids[0]
    assert client.get(f"/v1/favorloops/loops/{lid}", headers=auth(admin)).status_code == 404  # members only
    for u in (a, b):
        assert client.post(f"/v1/favorloops/loops/{lid}/respond", json={"accept": True}, headers=auth(u)).status_code == 200
    assert client.get(f"/v1/favorloops/loops/{lid}", headers=auth(a)).json()["status"] == "proposed"
    assert client.post(f"/v1/favorloops/loops/{lid}/respond", json={"accept": True}, headers=auth(c)).status_code == 200
    view = client.get(f"/v1/favorloops/loops/{lid}", headers=auth(a)).json()
    assert view["status"] == "active" and view["size"] == 3 and len(view["legs"]) == 3

    by_id = {u.id: u for u in (a, b, c)}
    for leg in view["legs"]:
        giver, receiver = by_id[leg["giver_id"]], by_id[leg["receiver_id"]]
        # the giver cannot confirm their own help, and a vague note is refused
        assert client.post(f"/v1/favorloops/legs/{leg['id']}/confirm", json={"status": "done", "note": LEG_NOTE},
                           headers=auth(giver)).status_code in (403, 404)
        assert client.post(f"/v1/favorloops/legs/{leg['id']}/confirm", json={"status": "done", "note": "thanks"},
                           headers=auth(receiver)).status_code in (400, 422)
        r = client.post(f"/v1/favorloops/legs/{leg['id']}/confirm", json={"status": "done", "note": LEG_NOTE},
                        headers=auth(receiver))
        assert r.status_code == 200, r.text
        assist_id = next(lg for lg in r.json()["legs"] if lg["id"] == leg["id"])["assist_id"]
        assert assist_id
        # the helper finds it in their inbox, accepts, and it shows on their profile
        inbox = client.get("/v1/assists/received", headers=auth(giver)).json()
        assert [x["id"] for x in inbox] == [assist_id] and inbox[0]["giver_id"] == receiver.id
        assert client.post(f"/v1/assists/{assist_id}/respond", json={"accept": True, "visible": True},
                           headers=auth(giver)).status_code == 200
        assert client.get(f"/v1/assists/user/{giver.id}", headers=auth(admin)).json()["count"] == 1
    assert client.get(f"/v1/favorloops/loops/{lid}", headers=auth(a)).json()["status"] == "completed"


def test_block_is_honoured_by_favor_loops_over_my_shoulder_and_assists(client, make_user):
    a, b, c, admin = make_user("Ada"), make_user("Bo"), make_user("Cy"), make_user("Admin")
    assert client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a)).status_code == 201

    # favor loops: a perfect two-way trade between A and B is never proposed...
    _item(client, a, "offer", PAIRS[0])
    _item(client, a, "need", PAIRS[1])
    _item(client, b, "offer", PAIRS[1])
    _item(client, b, "need", PAIRS[0])
    assert _run_loops(client, admin) == []
    assert client.get("/v1/favorloops/loops/mine", headers=auth(a)).json() == []
    assert client.get("/v1/favorloops/loops/mine", headers=auth(b)).json() == []
    # ...and C (who needs what A offers, offers what A needs) does not close a loop that routes help through B
    _item(client, c, "offer", PAIRS[1])
    _item(client, c, "need", PAIRS[0])
    ids = _run_loops(client, admin)
    assert len(ids) == 1
    assert client.get(f"/v1/favorloops/loops/{ids[0]}", headers=auth(b)).status_code == 404
    legs = client.get(f"/v1/favorloops/loops/{ids[0]}", headers=auth(a)).json()["legs"]
    assert {x for lg in legs for x in (lg["giver_id"], lg["receiver_id"])} == {a.id, c.id}

    # over my shoulder: B is the only confocal helper on call; A's request never pings B, C's does
    assert client.put("/v1/overmyshoulder/helper", headers=auth(b),
                      json={"skills_text": "confocal", "instruments": ["confocal"], "languages": ["en"]}).status_code == 200
    assert client.post("/v1/overmyshoulder/helper/on-call", json={"minutes": 60}, headers=auth(b)).status_code == 200
    body = {"instrument": "Confocal microscope", "problem": "Image goes black at 63x", "urgency": "high", "languages": ["en"]}
    ra = client.post("/v1/overmyshoulder/requests", json=body, headers=auth(a))
    assert ra.status_code == 201 and ra.json()["state"] == "unanswered", ra.text
    assert client.get("/v1/overmyshoulder/pings", headers=auth(b)).json() == []
    assert client.get(f"/v1/overmyshoulder/requests/{ra.json()['id']}", headers=auth(b)).status_code == 404
    assert client.post(f"/v1/overmyshoulder/requests/{ra.json()['id']}/accept", headers=auth(b)).status_code in (403, 404, 409)
    rc = client.post("/v1/overmyshoulder/requests", json=body, headers=auth(c))
    assert rc.status_code == 201 and rc.json()["state"] == "dispatching", rc.text
    assert [p["id"] for p in client.get("/v1/overmyshoulder/pings", headers=auth(b)).json()] == [rc.json()["id"]]
    # the block also works the other way round: B asks, A is the helper
    assert client.put("/v1/overmyshoulder/helper", headers=auth(a),
                      json={"skills_text": "HPLC", "instruments": ["hplc"], "languages": ["en"]}).status_code == 200
    assert client.post("/v1/overmyshoulder/helper/on-call", json={"minutes": 60}, headers=auth(a)).status_code == 200
    rb = client.post("/v1/overmyshoulder/requests", headers=auth(b),
                     json={"instrument": "HPLC", "problem": "Pressure spikes after injection", "languages": ["en"]})
    assert rb.status_code == 201 and rb.json()["state"] == "unanswered", rb.text
    assert client.get("/v1/overmyshoulder/pings", headers=auth(a)).json() == []

    # assists: no thank-you across a block in either direction, and the profile summary is hidden
    for giver, receiver in ((a, b), (b, a)):
        r = client.post("/v1/assists", headers=auth(giver), json={"receiver_id": receiver.id, "text": THANKS})
        assert r.status_code in (403, 404), r.text
    assert client.get(f"/v1/assists/user/{a.id}", headers=auth(b)).status_code == 404
    assert client.get(f"/v1/assists/user/{a.id}", headers=auth(c)).status_code == 200
