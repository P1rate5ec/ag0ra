import base64
import hashlib
from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core.ids import utcnow
from agora.modules.ifwevanish import service
from agora.modules.seal import api as seal
from tests.conftest import auth

SHA = hashlib.sha256(b"weights-v1").hexdigest()
SHA2 = hashlib.sha256(b"weights-v2").hexdigest()
KEY = base64.b64encode(b"K" * 32).decode()
KEY2 = base64.b64encode(b"L" * 32).decode()


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IFWEVANISH", "1")


def _setup(db, make_user):
    company, agora_agent, indep, rep, arb, cust, lapsed = (make_user() for _ in range(7))
    d = service.create_deposit(db, company.id, "Model X", SHA, KEY, {"uri": "s3://escrow/model.enc"},
                               [agora_agent.id, indep.id, rep.id], 2, arbiter_id=arb.id, heartbeat_days=30,
                               challenge_days=14)
    service.add_beneficiary(db, d.id, company.id, cust.id, "licence-123")
    service.add_beneficiary(db, d.id, company.id, lapsed.id, "licence-old", active_until=utcnow() - timedelta(days=1))
    return d, company, (agora_agent, indep, rep), arb, cust, lapsed


def test_missed_heartbeat_challenge_window_then_k_of_n_release(db, make_user):
    d, company, (a1, a2, _a3), _arb, cust, lapsed = _setup(db, make_user)
    assert seal.get_seal(db, d.key_seal_id)["release_policy"]["type"] == "k_of_n"
    now = utcnow()
    assert service.check_heartbeats(db, now + timedelta(days=29)) == []
    assert service.check_heartbeats(db, now + timedelta(days=31)) == [{"deposit_id": d.id,
                                                                       "action": "missed_heartbeat"}]
    assert service.check_heartbeats(db, now + timedelta(days=32)) == []  # idempotent
    with pytest.raises(HTTPException):
        service.approve_release(db, d.id, a1.id)  # window still open
    service.check_heartbeats(db, now + timedelta(days=46))
    assert d.state == "releasable"
    service.approve_release(db, d.id, a1.id)
    assert d.state == "releasable"
    with pytest.raises(HTTPException):
        service.key_for(db, d.id, cust.id)
    service.approve_release(db, d.id, a2.id)
    assert d.state == "released"
    got = service.key_for(db, d.id, cust.id)
    assert base64.b64decode(got["key_b64"]) == b"K" * 32 and got["ciphertext_location"]["uri"].startswith("s3://")
    with pytest.raises(HTTPException):
        service.key_for(db, d.id, lapsed.id)  # licence not active
    with pytest.raises(HTTPException):
        service.key_for(db, d.id, company.id)


def test_company_proves_alive_during_window(db, make_user):
    d, company, (a1, _a2, _a3), _arb, cust, _l = _setup(db, make_user)
    service.declare_dissolution(db, d.id, cust.id, "registry shows struck off")
    assert d.state == "release_pending" and d.trigger["kind"] == "dissolution"
    service.heartbeat(db, d.id, company.id)
    assert d.state == "active" and d.trigger == {}
    with pytest.raises(HTTPException):
        service.approve_release(db, d.id, a1.id)


def test_breach_only_by_arbiter_and_not_cancelled_by_heartbeat(db, make_user):
    d, company, _agents, arb, cust, _l = _setup(db, make_user)
    with pytest.raises(HTTPException):
        service.declare_breach(db, d.id, cust.id, "x")
    with pytest.raises(HTTPException):
        service.declare_dissolution(db, d.id, company.id, "x")  # company cannot trigger
    service.declare_breach(db, d.id, arb.id, "support obligations unmet for 90 days")
    with pytest.raises(HTTPException):
        service.heartbeat(db, d.id, company.id)
    service.withdraw_breach(db, d.id, arb.id)
    assert d.state == "active"


def test_version_heartbeat_reseals(db, make_user):
    d, company, _agents, _arb, _c, _l = _setup(db, make_user)
    old_key_seal = d.key_seal_id
    with pytest.raises(HTTPException):
        service.heartbeat(db, d.id, company.id, sha256=SHA2)  # new version needs its key
    service.heartbeat(db, d.id, company.id, sha256=SHA2, key_b64=KEY2, note="v2")
    assert d.version == 2 and d.artifact_sha256 == SHA2 and d.key_seal_id != old_key_seal
    assert seal.verify_hash(db, d.artifact_seal_id, SHA2)


def test_validation(db, make_user):
    company, a = make_user(), make_user()
    with pytest.raises(HTTPException):
        service.create_deposit(db, company.id, "x", SHA, KEY, {}, [a.id], 1)
    with pytest.raises(HTTPException):
        service.create_deposit(db, company.id, "x", SHA, KEY, {}, [a.id, company.id], 2)


def test_routes_roles_and_flag(client, db, make_user, monkeypatch):
    company, a1, a2, cust, other = (make_user() for _ in range(5))
    body = {"title": "M", "artifact_sha256": SHA, "key_b64": KEY, "release_agents": [a1.id, a2.id], "k": 2}
    r = client.post("/v1/ifwevanish/deposits", json=body, headers=auth(company))
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    assert client.post(f"/v1/ifwevanish/deposits/{did}/beneficiaries", json={"user_id": cust.id},
                       headers=auth(company)).status_code == 200
    assert client.get(f"/v1/ifwevanish/deposits/{did}", headers=auth(other)).status_code == 404
    r = client.get(f"/v1/ifwevanish/deposits/{did}", headers=auth(cust))
    assert r.json()["your_role"] == "beneficiary" and "history" not in r.json()
    assert client.post(f"/v1/ifwevanish/deposits/{did}/heartbeat", json={},
                       headers=auth(a1)).status_code == 403
    monkeypatch.setenv("AGORA_FLAG_IFWEVANISH", "0")
    assert client.get(f"/v1/ifwevanish/deposits/{did}", headers=auth(company)).status_code == 404
