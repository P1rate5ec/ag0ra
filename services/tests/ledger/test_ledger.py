from datetime import date

import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.modules.ledger import agreements as ag
from agora.modules.ledger import api
from agora.modules.ledger import contributions as co
from tests.conftest import auth


@pytest.fixture
def trio(db, make_user):
    a, b, c = make_user("Ada"), make_user("Bo"), make_user("Cy")
    g = groups.create_group(db, "Lab", a.id, [b.id, c.id], ai_policy="read")
    db.commit()
    return a, b, c, g


def test_agreement_lifecycle_and_sealing(db, trio, monkeypatch):
    a, b, c, g = trio
    sealed = {}
    import sys
    import types

    mod = types.ModuleType("agora.modules.seal.api")
    mod.seal_payload = lambda db, owner, payload, kind, meta: sealed.update(kind=kind) or {"seal_id": "s1", "sha256": "ab" * 32}
    pkg = types.ModuleType("agora.modules.seal")
    pkg.api = mod
    monkeypatch.setitem(sys.modules, "agora.modules.seal", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.seal.api", mod)
    x = ag.create_agreement(db, g.id, a.id, authorship_order=[c.id, a.id])
    ag.propose(db, x.id, a.id)
    assert x.status == "proposed"
    for u in (a, b):
        assert ag.sign(db, x.id, u.id)["activated"] is False
    with pytest.raises(HTTPException):
        ag.sign(db, x.id, b.id)
    assert ag.sign(db, x.id, c.id)["activated"] is True
    assert x.status == "active" and sealed["kind"] == "collaboration_agreement"
    assert ag.authorship_order(db, g.id) == [c.id, a.id]
    # amend: old stays active until the new version is fully signed
    ag.amend(db, x.id, b.id, "swap order")
    ag.edit_draft(db, x.id, b.id, authorship_order=[a.id, c.id, b.id])
    ag.propose(db, x.id, b.id)
    assert ag.authorship_order(db, g.id) == [c.id, a.id]
    for u in (a, b, c):
        ag.sign(db, x.id, u.id)
    assert x.status == "amended" and ag.authorship_order(db, g.id) == [a.id, c.id, b.id]
    d = ag.agreement_dict(db, x)
    assert d["versions"][0]["status"] == "superseded" and "not legal advice" in d["disclaimer"]


def test_seal_missing_falls_back_to_local_hash(db, trio, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "agora.modules.seal", None)
    monkeypatch.setitem(sys.modules, "agora.modules.seal.api", None)
    a, b, c, g = trio
    x = ag.create_agreement(db, g.id, a.id)
    ag.propose(db, x.id, a.id)
    for u in (a, b, c):
        ag.sign(db, x.id, u.id)
    v = ag.agreement_dict(db, x)["versions"][0]
    assert v["sha256"] and len(v["sha256"]) == 64 and v["seal_id"] is None


def test_ledger_credit_flow(db, trio):
    a, b, c, g = trio
    e1 = co.log_contribution(db, g.id, "paper1", a.id, "code", "pipeline", on=date(2026, 1, 1))
    co.log_contribution(db, g.id, "paper1", b.id, "writing", "draft")
    e3 = co.log_contribution(db, g.id, "paper1", c.id, "idea", "the idea")
    co.review(db, e1.id, b.id, "confirm")
    co.review(db, e3.id, a.id, "dispute", "not mine")
    with pytest.raises(HTTPException):
        co.review(db, e1.id, a.id, "confirm")
    fixed = co.log_contribution(db, g.id, "paper1", a.id, "analysis", "stats", corrects_id=e1.id)
    st = api.credit_statement(db, g.id, "paper1")
    names = [x["name"] for x in st["authors"]]
    assert "Cy" not in names  # disputed excluded
    assert st["roles"]["Formal analysis"] == ["Ada"] and "Software" not in st["roles"]  # superseded excluded
    assert "Bo: Writing - original draft." in st["statement"]
    assert fixed.id
    assert len(api.contributions_for(db, "paper", "paper1")) == 4
    s = co.summary(db, g.id)
    assert s["per_person"][a.id] == {"analysis": 1} and s["disputed"] == 1
    assert "contributions" in api.export_user_data(db, a.id)


def test_routes_and_idor(client, db, trio, make_user):
    a, _b, _c, g = trio
    outsider = make_user("Out")
    h = auth(a)
    r = client.post("/v1/ledger/contributions", headers=h, json={"group_id": g.id, "subject_id": "p", "kind": "data", "description": "d"})
    assert r.status_code == 201
    assert client.get(f"/v1/ledger/groups/{g.id}/contributions", headers=auth(outsider)).status_code == 403
    assert client.post("/v1/ledger/contributions", headers=auth(outsider), json={"group_id": g.id, "subject_id": "p", "kind": "data"}).status_code == 403
    assert client.get(f"/v1/ledger/groups/{g.id}/credit/p", headers=h).json()["authors"][0]["name"] == "Ada"
    agent = make_user("Bot", is_agent=True)
    groups.add_member(db, g.id, agent.id)
    db.commit()
    assert client.post("/v1/ledger/contributions", headers=auth(agent), json={"group_id": g.id, "subject_id": "p", "kind": "data"}).status_code == 403
    r = client.post("/v1/ledger/agreements", headers=h, json={"group_id": g.id})
    aid = r.json()["id"]
    assert client.post(f"/v1/ledger/agreements/{aid}/propose", headers=h).status_code == 200
    assert client.post(f"/v1/ledger/agreements/{aid}/sign", headers=auth(outsider), json={}).status_code == 403
    assert client.get(f"/v1/ledger/agreements/{aid}", headers=auth(outsider)).status_code == 403
    assert client.post(f"/v1/ledger/agreements/{aid}/sign", headers=auth(agent), json={}).status_code == 403
