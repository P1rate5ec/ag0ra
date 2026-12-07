import hashlib
from datetime import timedelta

import pytest

import agora.modules.rulebooks.handlers  # noqa: F401 - registers the governance action
from agora.core.groups import create_group, remove_member
from agora.modules.ipregistry import api as ip_api
from agora.modules.rulebooks import api, service
from tests.conftest import auth

H = hashlib.sha256(b"thing").hexdigest()


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_RULEBOOKS", "1")


def _adopt(client, db, users, g, template, params=None):
    r = client.post(f"/v1/rulebooks/groups/{g.id}/propose", json={"template": template, "params": params or {}},
                    headers=auth(users[0]))
    assert r.status_code == 200, r.text
    for u in users:
        v = client.post(f"/v1/governance/proposals/{r.json()['proposal_id']}/vote", json={"choice": "yes"}, headers=auth(u))
        assert v.status_code in (200, 201), v.text
    return r.json()


def test_split_is_exact_and_deterministic():
    s = service.split_bps({"b": 1, "a": 1, "c": 1})
    assert sum(s.values()) == 10000 and s == {"a": 3334, "b": 3333, "c": 3333}
    assert service.split_bps({"x": 2, "y": 1}) == {"x": 6667, "y": 3333}


def test_equal_rulebook_adopted_by_vote_and_applied(client, db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    g = create_group(db, "Lab", a.id, [b.id, c.id])
    db.commit()
    rb = _adopt(client, db, [a, b, c], g, "equal")
    assert api.active_rulebook(db, g.id)["id"] == rb["id"]
    t = ip_api.create_title(db, a.id, "dataset", "D", H, group_id=g.id)
    assert sum(o["share_bps"] for o in t["owners"]) == 10000 and len(t["owners"]) == 3
    assert t["rulebook"]["template"] == "equal" and t["status"] == "asserted"
    assert "cannot override" in rb["statement"]


def test_by_contribution_uses_ledger(client, db, make_user, monkeypatch):
    a, b = make_user(), make_user()
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    _adopt(client, db, [a, b], g, "by_contribution", {"kind_weights": {"code": 3}})
    from agora.modules.ledger import api as ledger_api

    monkeypatch.setattr(ledger_api, "contributions_for", lambda db, k, s: [
        {"id": "1", "group_id": g.id, "user_id": a.id, "kind": "code", "status": "confirmed"},
        {"id": "2", "group_id": g.id, "user_id": b.id, "kind": "idea", "status": "unconfirmed"},
        {"id": "3", "group_id": g.id, "user_id": b.id, "kind": "idea", "status": "disputed"}])
    d = api.default_owners(db, g.id, "proj")
    assert {o["user_id"]: o["share_bps"] for o in d["owners"]} == {a.id: 7500, b.id: 2500}
    assert d["owners"] == api.default_owners(db, g.id, "proj")["owners"]  # deterministic


def test_funder_first_and_lab_owned(client, db, make_user):
    a, b = make_user(), make_user()
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    _adopt(client, db, [a, b], g, "funder_first", {"funder_name": "Fund", "funder_bps": 4000, "notice": "Grant X"})
    d = api.default_owners(db, g.id)
    assert d["owners"][0] == {"user_id": None, "name": "Fund", "share_bps": 4000, "basis": "rulebook: funder/employer first"}
    assert sum(o["share_bps"] for o in d["owners"]) == 10000 and d["notice"] == "Grant X" and d["notes"]
    _adopt(client, db, [a, b], g, "lab_owned", {"lab_name": "Univ Lab"})
    t = ip_api.create_title(db, a.id, "model", "M", H, group_id=g.id)
    assert t["owners"][0]["name"] == "Univ Lab" and set(t["awaiting_cosign"]) == {a.id, b.id}


def test_validation(client, db, make_user):
    a = make_user()
    g = create_group(db, "Lab", a.id, [])
    db.commit()
    r = client.post(f"/v1/rulebooks/groups/{g.id}/propose", json={"template": "lab_owned"}, headers=auth(a))
    assert r.status_code == 422
    assert client.post(f"/v1/rulebooks/groups/{g.id}/propose", json={"template": "equal"},
                       headers=auth(make_user())).status_code == 404


def test_objection_window_and_exit(client, db, make_user, monkeypatch):
    a, b = make_user(), make_user()
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    _adopt(client, db, [a, b], g, "equal", {"objection_days": 7, "exit_rule": "existing_only"})
    t = ip_api.create_title(db, a.id, "code", "C", H, group_id=g.id)
    db.commit()
    r = client.post(f"/v1/rulebooks/titles/{t['id']}/object", json={"reason": "I did more"}, headers=auth(b))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "disputed"
    t2 = ip_api.create_title(db, a.id, "code", "C2", H, group_id=g.id)
    db.commit()
    from agora.modules.rulebooks import router as rb_router

    later = rb_router.utcnow() + timedelta(days=8)
    monkeypatch.setattr(rb_router, "utcnow", lambda: later)
    assert client.post(f"/v1/rulebooks/titles/{t2['id']}/object", json={"reason": "x"}, headers=auth(b)).status_code == 409
    remove_member(db, g.id, b.id)
    d = api.default_owners(db, g.id)
    assert [o["user_id"] for o in d["owners"]] == [a.id]
    assert api.export_user_data(db, b.id)["exits"][0]["rule"] == "existing_only"


def test_flag_off(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_RULEBOOKS", "0")
    assert client.get("/v1/rulebooks/templates", headers=auth(make_user())).status_code == 404
