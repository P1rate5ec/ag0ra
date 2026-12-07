import hashlib

import pytest

from agora.core.groups import create_group
from agora.modules.humanhand import api
from tests.conftest import auth

H = hashlib.sha256(b"chat message 42").hexdigest()


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_HUMANHAND", "1")


def _setup(client, db, make_user):
    a, b, s = make_user("Ada"), make_user("Ben"), make_user("Sam")
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    r = client.post("/v1/humanhand/records", json={"item_id": "work1", "title": "Paper", "group_id": g.id}, headers=auth(a))
    assert r.status_code == 200, r.text
    return a, b, s, g, r.json()["id"]


def test_full_flow_confirm_seal_export(client, db, make_user, monkeypatch):
    a, b, s, _g, rid = _setup(client, db, make_user)
    e1 = client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "conception", "happened_at": "2026-11-01", "summary": "Posed the question",
        "evidence": [{"type": "chat", "ref": "msg-42", "sha256": H}]}).json()
    assert e1["confirmed"] is True
    e2 = client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "ai_output_selection", "user_id": b.id, "happened_at": "2026-11-03"}).json()
    assert e2["confirmed"] is False
    client.post(f"/v1/humanhand/records/{rid}/ai-uses", headers=auth(a),
                json={"agent_or_model": "Lab assistant agent", "tasks": ["literature search", "code drafting"]})
    j = client.get(f"/v1/humanhand/records/{rid}/export/journal", headers=auth(b)).json()
    assert "(unverified)" in j["statement_text"] and "Lab assistant agent" in j["statement_text"]
    assert client.post(f"/v1/humanhand/records/{rid}/seal", headers=auth(a)).status_code == 422  # b not confirmed
    assert client.post(f"/v1/humanhand/entries/{e2['id']}/confirm", headers=auth(a)).status_code == 404
    assert client.post(f"/v1/humanhand/entries/{e2['id']}/confirm", headers=auth(b)).json()["confirmed"]
    sealed = client.post(f"/v1/humanhand/records/{rid}/seal", headers=auth(a)).json()
    assert sealed["status"] == "sealed" and sealed["seal_id"] and sealed["record_sha256"]
    assert client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "conception", "happened_at": "2026-11-05"}).status_code == 422
    j = client.get(f"/v1/humanhand/records/{rid}/export/journal", headers=auth(a)).json()
    assert "(unverified)" not in j["statement_text"] and "ICMJE" in j["note"]
    inv = client.get(f"/v1/humanhand/records/{rid}/export/inventorship", headers=auth(b)).json()
    assert "legal determination" in inv["note"] and inv["proofs"] and inv["conception_entries"][0]["name"] == "Ada"
    assert inv["unverified"] == []
    assert client.get(f"/v1/humanhand/records/{rid}", headers=auth(s)).status_code == 404


def test_evidence_is_references_only(client, db, make_user):
    a, _b, s, _g, rid = _setup(client, db, make_user)
    bad = client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "conception", "happened_at": "2026-11-01", "evidence": [{"type": "email", "ref": "x"}]})
    assert bad.status_code == 422
    ok = client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "key_decision", "happened_at": "2026-11-01",
        "evidence": [{"type": "chat", "ref": "m1", "text": "secret content"}]}).json()
    assert ok["evidence"] == [{"type": "chat", "ref": "m1", "sha256": None}]
    assert client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={
        "category": "conception", "user_id": s.id, "happened_at": "2026-11-01"}).status_code == 422  # not a member


def test_import_agent_audit_and_agents_cannot_write(client, db, make_user, monkeypatch):
    a, _b, _s, _g, rid = _setup(client, db, make_user)
    from agora.modules.agents import api as agents_api

    monkeypatch.setattr(agents_api, "audit_summary", lambda db, gid: [
        {"agent_id": "ag1", "agent_name": "Scout", "actions": ["search"], "count": 3}], raising=False)
    r = client.post(f"/v1/humanhand/records/{rid}/ai-uses/import", headers=auth(a)).json()
    assert r["imported"][0]["source"] == "agents_audit" and r["imported"][0]["detail"]["count"] == 3
    bot = make_user("Bot", is_agent=True, owner_user_id=a.id)
    db.commit()
    assert client.post("/v1/humanhand/records", json={"item_id": "w", "title": "t"}, headers=auth(bot)).status_code == 403


def test_user_deleted_and_export(client, db, make_user):
    a, b, _s, _g, rid = _setup(client, db, make_user)
    client.post(f"/v1/humanhand/records/{rid}/entries", headers=auth(a), json={"category": "conception",
                "user_id": b.id, "happened_at": "2026-11-01"})
    assert api.export_user_data(db, b.id)["my_entries"]
    api.delete_user_data(db, b.id)
    assert api.export_user_data(db, b.id)["my_entries"] == []
    api.delete_user_data(db, a.id)
    assert api.get_record(db, rid) is None  # draft deleted


def test_flag_off(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_HUMANHAND", "0")
    assert client.get("/v1/humanhand/categories", headers=auth(make_user())).status_code == 404
