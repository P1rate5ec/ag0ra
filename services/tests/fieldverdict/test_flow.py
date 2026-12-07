import random

from agora.modules.fieldverdict import service
from agora.modules.houseexam.runners import FakeRunner
from tests.conftest import auth

FIELD = "structural biology"


def _verify(monkeypatch, users):
    ids = {u.id for u in users}
    monkeypatch.setattr(service, "verified_fields", lambda db, uid: {FIELD} if uid in ids else set())


def _models(client, admin):
    out = []
    for label, vendor, dom in (("Alpha", "AlphaAI", "alpha.ai"), ("Beta", "BetaCo", "beta.co")):
        out.append(client.post("/v1/fieldverdict/admin/models", json={"label": label, "vendor": vendor,
                               "vendor_domains": [dom], "provider": f"fake:{label}", "zero_retention": True},
                               headers=auth(admin, "admin")).json())
    client.post("/v1/fieldverdict/admin/models", json={"label": "Leaky", "vendor": "L", "provider": "fake:Leaky"},
                headers=auth(admin, "admin"))
    return out


def test_end_to_end(db, make_user, client, monkeypatch):
    monkeypatch.setenv("AGORA_FIELDVERDICT_MIN_VOTERS", "2")
    monkeypatch.setenv("AGORA_FIELDVERDICT_MIN_VOTES", "2")
    admin = make_user("Admin")
    p1, p2, p3 = make_user("P1"), make_user("P2"), make_user("P3")
    stranger, vendor_emp = make_user("S"), make_user("V", email="v@alpha.ai")
    _verify(monkeypatch, [p1, p2, p3, vendor_emp])
    _models(client, admin)
    assert client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": "Q?"},
                       headers=auth(stranger)).status_code == 403
    for i in range(3):
        assert client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": f"secret q {i}"},
                           headers=auth(p1)).status_code == 200
    leaky = FakeRunner(default="leaky")
    service.set_runner_override("fake:Alpha", FakeRunner(default="great answer"))
    service.set_runner_override("fake:Beta", FakeRunner(default="weak answer"))
    service.set_runner_override("fake:Leaky", leaky)
    try:
        assert client.post(f"/v1/fieldverdict/admin/fields/{FIELD}/collect", headers=auth(admin, "admin")).json() == \
            {"answers_created": 6}
    finally:
        for k in ("fake:Alpha", "fake:Beta", "fake:Leaky"):
            service.set_runner_override(k, None)
    assert leaky.seen == []  # never sent to a provider without zero-retention terms
    # owner does not get their own questions by default
    assert client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(p1)).status_code == 404
    # vendor employee (email domain) gets nothing involving Alpha
    assert client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(vendor_emp)).status_code == 404
    for voter in (p2, p3):
        for _ in range(3):
            m = client.get(f"/v1/fieldverdict/fields/{FIELD}/matchup", headers=auth(voter)).json()
            assert "Alpha" not in str(m) and "AlphaAI" not in str(m)
            choice = "A" if m["answer_a"] == "great answer" else "B"
            assert client.post(f"/v1/fieldverdict/matchups/{m['matchup_id']}/vote", json={"choice": choice},
                               headers=auth(voter)).status_code == 200
    board = client.get(f"/v1/fieldverdict/leaderboard/{FIELD}").json()
    assert board["published"] and board["models"][0]["model"] == "Alpha"
    assert "secret" not in str(board)


def test_unpublished_below_minimum_and_gold(db, make_user, client, monkeypatch):
    p1, p2 = make_user("P1"), make_user("P2")
    admin = make_user("Admin")
    _verify(monkeypatch, [p1, p2])
    _models(client, admin)
    r = client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": "gold q", "is_gold": True,
                                                       "decoy": "obviously wrong"}, headers=auth(p1))
    assert r.status_code == 200
    service.set_runner_override("fake:Alpha", FakeRunner(default="ok"))
    service.set_runner_override("fake:Beta", FakeRunner(default="ok2"))
    try:
        service.collect_answers(db, FIELD)
    finally:
        service.set_runner_override("fake:Alpha", None)
        service.set_runner_override("fake:Beta", None)
    m = service.next_matchup(db, p2.id, FIELD, rng=random.Random(1))
    wrong = "A" if m["answer_a"] == "obviously wrong" else "B"
    mu = service.vote(db, p2.id, m["matchup_id"], wrong)
    assert mu.gold_passed is False
    assert service.voter_quality(db, FIELD)[p2.id] == 0.0
    assert client.get(f"/v1/fieldverdict/leaderboard/{FIELD}").json()["published"] is False


def test_declared_conflict_and_export_delete(db, make_user, client, monkeypatch):
    from agora.core import events
    from agora.modules.fieldverdict import api

    p1 = make_user("P1")
    _verify(monkeypatch, [p1])
    client.post("/v1/fieldverdict/conflicts", json={"vendor": "BetaCo"}, headers=auth(p1))
    assert "betaco" in client.get("/v1/fieldverdict/me", headers=auth(p1)).json()["conflicted_vendors"]
    client.post("/v1/fieldverdict/questions", json={"field": FIELD, "text": "mine"}, headers=auth(p1))
    assert api.export_user_data(db, p1.id)["questions"][0]["text"] == "mine"
    events.publish(db, "user.deleted", {"user_id": p1.id})
    db.flush()
    assert api.export_user_data(db, p1.id)["questions"] == []
