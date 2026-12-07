import pytest

from agora.core import events, groups
from agora.modules.settleit import api as si_api
from agora.modules.settleit.models import SIDispute
from tests.conftest import auth

TEST = {"protocol": "Run assay twice at 37C and compare the means.",
        "success_criteria": {"a_supported": "mean A > mean B by 10%", "b_supported": "mean B > mean A by 10%"},
        "inconclusive_criteria": "difference under 10% either way"}


@pytest.fixture
def trio(make_user):
    return make_user("Ann"), make_user("Ben"), make_user("Lab")


def start(client, a, b, topic="Does X cause Y"):
    r = client.post("/v1/settleit/disputes", json={"other_user_id": b.id, "topic": topic}, headers=auth(a))
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    assert client.post(f"/v1/settleit/disputes/{did}/respond", json={"accept": True}, headers=auth(b)).status_code == 200
    for u, txt in ((a, "X causes Y"), (b, "X does not cause Y")):
        r = client.put(f"/v1/settleit/disputes/{did}/claim", json={"claim": txt, "would_change_mind": "a 10% gap", "prediction": txt},
                       headers=auth(u))
        assert r.status_code == 200
    return did


def sealed(client, a, b):
    did = start(client, a, b)
    assert client.post(f"/v1/settleit/disputes/{did}/tests", json=TEST, headers=auth(a)).status_code == 201
    assert client.post(f"/v1/settleit/disputes/{did}/sign", json={"version": 1}, headers=auth(a)).json()["status"] == "negotiating"
    r = client.post(f"/v1/settleit/disputes/{did}/sign", json={"version": 1}, headers=auth(b))
    assert r.json()["status"] == "sealed" and r.json()["seal_id"]
    return did


def test_claims_locked_after_signature_and_ownership(client, trio, make_user):
    a, b, _ = trio
    did = start(client, a, b)
    client.post(f"/v1/settleit/disputes/{did}/tests", json=TEST, headers=auth(a))
    client.post(f"/v1/settleit/disputes/{did}/sign", json={"version": 1}, headers=auth(a))
    r = client.put(f"/v1/settleit/disputes/{did}/claim", json={"prediction": "changed"}, headers=auth(b))
    assert r.status_code == 409
    # a new version resets signatures; claims editable again
    client.post(f"/v1/settleit/disputes/{did}/tests", json=TEST, headers=auth(b))
    assert client.put(f"/v1/settleit/disputes/{did}/claim", json={"prediction": "changed"}, headers=auth(b)).status_code == 200
    assert client.post(f"/v1/settleit/disputes/{did}/sign", json={"version": 1}, headers=auth(b)).status_code == 409
    outsider = make_user("Out")
    assert client.get(f"/v1/settleit/disputes/{did}", headers=auth(outsider)).status_code == 404
    assert client.post(f"/v1/settleit/disputes/{did}/sign", json={"version": 2}, headers=auth(outsider)).status_code == 404


def test_test_needs_claims_and_criteria(client, trio):
    a, b, _ = trio
    r = client.post("/v1/settleit/disputes", json={"other_user_id": b.id, "topic": "topic here"}, headers=auth(a))
    did = r.json()["id"]
    client.post(f"/v1/settleit/disputes/{did}/respond", json={"accept": True}, headers=auth(b))
    assert client.post(f"/v1/settleit/disputes/{did}/tests", json=TEST, headers=auth(a)).status_code == 400
    did = start(client, a, b)
    bad = {**TEST, "success_criteria": {"only": "one"}}
    assert client.post(f"/v1/settleit/disputes/{did}/tests", json=bad, headers=auth(a)).status_code == 400


def test_agents_cannot_sign_or_be_party(client, trio, make_user):
    a, b, _ = trio
    bot = make_user("Bot", is_agent=True)
    assert client.post("/v1/settleit/disputes", json={"other_user_id": bot.id, "topic": "topic here"}, headers=auth(a)).status_code == 400
    assert client.post("/v1/settleit/disputes", json={"other_user_id": b.id, "topic": "topic here"}, headers=auth(bot)).status_code == 403


def test_full_flow_with_escrow_and_page(client, trio, db):
    a, b, lab = trio
    did = sealed(client, a, b)
    assert client.get(f"/v1/settleit/disputes/{did}", headers=auth(lab)).status_code == 404  # lab sees nothing before it is asked
    r = client.post(f"/v1/settleit/disputes/{did}/lab", json={"lab_user_id": lab.id, "amount_minor": 5000}, headers=auth(a))
    assert r.status_code == 200 and r.json()["status"] == "sealed"
    assert client.post(f"/v1/settleit/disputes/{did}/lab/approve", json={}, headers=auth(b)).json()["status"] == "lab_pending"
    assert client.post(f"/v1/settleit/disputes/{did}/lab/answer", json={"accept": True}, headers=auth(a)).status_code == 404
    r = client.post(f"/v1/settleit/disputes/{did}/lab/answer", json={"accept": True}, headers=auth(lab))
    assert r.json()["status"] == "running" and r.json()["escrow_deal_id"]
    # outcome must be one of the pre-agreed keys; only the lab submits
    assert client.post(f"/v1/settleit/disputes/{did}/result", json={"outcome": "a_wins"}, headers=auth(lab)).status_code == 400
    assert client.post(f"/v1/settleit/disputes/{did}/result", json={"outcome": "a_supported"}, headers=auth(a)).status_code == 404
    r = client.post(f"/v1/settleit/disputes/{did}/result", json={"outcome": "inconclusive", "observations": "gap 3%"}, headers=auth(lab))
    assert r.status_code == 201 and r.json()["seal_id"]
    assert client.post(f"/v1/settleit/disputes/{did}/responses", json={"text": "Fair enough."}, headers=auth(a)).status_code == 201
    assert client.post(f"/v1/settleit/disputes/{did}/responses", json={"text": "again"}, headers=auth(a)).status_code == 409
    page = client.get(f"/v1/settleit/disputes/{did}", headers=auth(b)).json()["page"]
    assert page["result"]["outcome"] == "inconclusive" and page["agreed_test"]["sealed_sha256"]
    assert page["claims_and_predictions"]["A"]["prediction"] and len(page["responses"]) == 1
    assert "winner" in page["note"] and "winner" not in page["result"]


def test_conflicts_block_lab(client, trio, make_user, db, monkeypatch):
    a, b, lab = trio
    did = sealed(client, a, b)
    # shared group with party A
    groups.create_group(db, "Shared", a.id, [lab.id])
    db.commit()
    r = client.post(f"/v1/settleit/disputes/{did}/lab", json={"lab_user_id": lab.id}, headers=auth(a))
    assert r.status_code == 409 and "shares a group" in r.json()["detail"]
    assert si_api.conflict_reasons(db, lab.id, a.id, b.id)
    # co-author overlap with party B
    other = make_user("Other")
    from agora.modules.integrations import api as integ
    monkeypatch.setattr(integ, "coauthor_keys", lambda db, uid: {"k1"} if uid in (b.id, other.id) else set())
    r = client.post(f"/v1/settleit/disputes/{did}/lab", json={"lab_user_id": other.id}, headers=auth(a))
    assert r.status_code == 409 and "co-authors" in r.json()["detail"]
    # connection
    from agora.modules.requests import api as req
    monkeypatch.setattr(req, "are_connected", lambda db, x, y: {x, y} == {a.id, other.id})
    monkeypatch.setattr(integ, "coauthor_keys", lambda db, uid: set())
    assert "connected" in client.post(f"/v1/settleit/disputes/{did}/lab", json={"lab_user_id": other.id}, headers=auth(b)).json()["detail"]


def test_candidates_filtered(client, trio, make_user, db, monkeypatch):
    a, b, lab = trio
    other = make_user("Other")
    did = sealed(client, a, b)
    groups.create_group(db, "Shared", b.id, [other.id])
    db.commit()
    from agora.modules.matching import api as matching
    monkeypatch.setattr(matching, "search_people", lambda db, text, exclude_user_ids=(), limit=20:
                        [{"user_id": other.id, "score": 1.0, "why": ""}, {"user_id": lab.id, "score": 0.5, "why": ""}])
    out = client.get(f"/v1/settleit/disputes/{did}/lab-candidates", headers=auth(a)).json()
    assert [c["user_id"] for c in out] == [lab.id]


def test_public_page_flag_and_consent(client, trio, monkeypatch):
    a, b, lab = trio
    did = sealed(client, a, b)
    assert client.put(f"/v1/settleit/disputes/{did}/publish", json={"publish": True}, headers=auth(a)).status_code == 404
    monkeypatch.setenv("AGORA_FLAG_SETTLEIT_PUBLISH", "1")
    assert client.put(f"/v1/settleit/disputes/{did}/publish", json={"publish": True}, headers=auth(a)).status_code == 200
    assert client.get(f"/v1/settleit/public/{did}", headers=auth(lab)).status_code == 404


def test_export_and_delete(client, trio, db):
    a, b, _ = trio
    did = start(client, a, b)
    assert si_api.export_user_data(db, a.id)["claims"][0]["claim"] == "X causes Y"
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert si_api.export_user_data(db, a.id)["claims"] == []
    assert db.get(SIDispute, did).status == "cancelled"
