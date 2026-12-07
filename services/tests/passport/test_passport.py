from __future__ import annotations

import pytest

from agora.core import groups as core_groups
from agora.core.ids import utcnow
from agora.modules.passport import api, signing
from agora.modules.passport.models import SpendRecord
from tests.conftest import auth


def mkagent(client, owner, scopes=("groups.read",), name="Scout"):
    a = client.post("/v1/byoagent/agents", json={"name": name}, headers=auth(owner)).json()
    t = client.post(f"/v1/byoagent/agents/{a['id']}/tokens", json={"scopes": list(scopes)}, headers=auth(owner)).json()
    return a, t


def allow(client, owner, agent, tx=1000, day=2000, month=5000, purposes=("data",), cps=None):
    r = client.put(f"/v1/passport/agents/{agent['id']}/allowance", headers=auth(owner),
                   json={"per_tx_minor": tx, "per_day_minor": day, "per_month_minor": month, "purposes": list(purposes), "counterparties": cps})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- passport

def test_passport_public_signed_and_verifiable(client, make_user, db):
    o = make_user("Olivia Owner")
    a, _ = mkagent(client, o, ["groups.read", "groups.post"])
    g = core_groups.create_group(db, "Secret Lab Group", o.id, ai_policy="post")
    db.commit()
    gr = client.post(f"/v1/byoagent/agents/{a['id']}/group-grants", json={"group_id": g.id, "scopes": ["read", "post"]}, headers=auth(o))
    assert gr.status_code == 201, gr.text
    api.record_test(db, a["id"], "house_exam", "Stats basics", "pass", "seal:abc", "v1")
    db.commit()
    r = client.get(f"/v1/passport/{a['id']}")  # no auth
    assert r.status_code == 200
    doc = r.json()
    assert doc["is_ai"] and doc["owner"] == {"kind": "name", "name": "Olivia Owner"}
    assert doc["permissions"]["scopes"] == ["groups.post", "groups.read"] and doc["permissions"]["groups_may_post_count"] == 1
    assert doc["tests_passed"][0]["name"] == "Stats basics" and "Secret Lab Group" not in str(doc)
    assert client.post("/v1/passport/verify", json={"passport": doc}).json()["valid"]
    doc["tests_passed"][0]["result"] = "fail"
    assert not client.post("/v1/passport/verify", json={"passport": doc}).json()["valid"]
    assert client.get("/v1/passport/keys").json()["alg"] == "Ed25519"
    assert "Stats basics" in client.get(f"/v1/passport/{a['id']}?format=html").text


def test_passport_counts_only_groups_the_byo_agent_was_granted(client, make_user, db):
    """A BYO agent never inherits its owner's reach: the passport counts/lists only per-agent "post" grants."""
    o = make_user()
    a, _ = mkagent(client, o, ["groups.read", "groups.post"])
    granted = core_groups.create_group(db, "Granted", o.id, ai_policy="post")
    core_groups.create_group(db, "Owner only", o.id, ai_policy="post")
    read_only = core_groups.create_group(db, "Read only", o.id, ai_policy="post")
    db.commit()
    doc = client.get(f"/v1/passport/{a['id']}").json()
    assert doc["permissions"]["groups_may_post_count"] == 0  # owner is in 3 post groups, agent granted none
    assert client.get(f"/v1/passport/agents/{a['id']}/groups", headers=auth(o)).json() == []
    for gid, scopes in ((granted.id, ["read", "post"]), (read_only.id, ["read"])):
        r = client.post(f"/v1/byoagent/agents/{a['id']}/group-grants", json={"group_id": gid, "scopes": scopes}, headers=auth(o))
        assert r.status_code == 201, r.text
    assert client.get(f"/v1/passport/{a['id']}").json()["permissions"]["groups_may_post_count"] == 1
    listed = client.get(f"/v1/passport/agents/{a['id']}/groups", headers=auth(o)).json()
    assert listed == [{"group_id": granted.id, "name": "Granted"}]
    other = make_user()
    assert client.get(f"/v1/passport/agents/{a['id']}/groups", headers=auth(other)).status_code == 404


def test_passport_ed25519_third_party_verification(client, make_user, monkeypatch):
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    monkeypatch.setenv("AGORA_PASSPORT_ED25519_SEED", base64.b64encode(b"\x01" * 32).decode())
    o = make_user()
    a, _ = mkagent(client, o)
    doc = client.get(f"/v1/passport/{a['id']}").json()
    pub = client.get("/v1/passport/keys").json()
    assert not pub["ephemeral"] and doc["signature"]["key_id"] == pub["key_id"]
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub["public_key"]))
    key.verify(base64.urlsafe_b64decode(doc["signature"]["value"]), signing.canonical(doc))  # raises if invalid


def test_passport_hmac_mode(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_PASSPORT_HMAC_KEY", "k" * 32)
    o = make_user()
    a, _ = mkagent(client, o)
    doc = client.get(f"/v1/passport/{a['id']}").json()
    assert doc["signature"]["alg"] == "HS256" and signing.verify(doc)
    monkeypatch.setenv("AGORA_PASSPORT_HMAC_KEY", "other" * 8)
    assert not signing.verify(doc)


def test_passport_pen_name_and_privacy(client, make_user, monkeypatch):
    o, other = make_user("Real Name"), make_user()
    a, _ = mkagent(client, o)
    from agora.modules.profile import api as profile
    monkeypatch.setattr(profile, "persona_for", lambda db, uid: {"pen_name": "Quark", "badges": ["PhD"], "is_pseudonym": True})
    assert client.put(f"/v1/passport/agents/{a['id']}/prefs", json={"owner_display": "pen_name"}, headers=auth(other)).status_code == 404
    assert client.put(f"/v1/passport/agents/{a['id']}/prefs", json={"owner_display": "bogus"}, headers=auth(o)).status_code == 400
    client.put(f"/v1/passport/agents/{a['id']}/prefs", json={"owner_display": "pen_name"}, headers=auth(o))
    doc = client.get(f"/v1/passport/{a['id']}").json()
    assert doc["owner"]["name"] == "Quark" and "Real Name" not in str(doc)
    assert client.get("/v1/passport/nonexistent").status_code == 404


def test_passport_track_record_and_revocation(client, make_user, db):
    from agora.modules.agents.models import Approval
    o = make_user()
    a, t = mkagent(client, o)
    h = {"Authorization": f"Bearer {t['token']}"}
    for _ in range(2):
        client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_my_groups"}}, headers=h)
    for st in ("approved", "approved", "rejected", "pending"):
        db.add(Approval(owner_id=o.id, agent_id=a["id"], action="post", payload={}, status=st))
    db.commit()
    tr = client.get(f"/v1/passport/{a['id']}").json()["track_record"]
    assert tr == {"actions": 2, "approvals_granted": 2, "approvals_refused": 1, "approvals_pending": 1, "reports_upheld": 0}
    # a resolved, upheld report against the agent
    from agora.modules.moderation.models import Report
    db.add(Report(reporter_id=None, target_kind="agent", target_id=a["id"], target_user_id=a["user_id"], reason="spam", status="resolved", resolution="warn"))
    db.add(Report(reporter_id=None, target_kind="agent", target_id=a["id"], target_user_id=a["user_id"], reason="spam", status="resolved", resolution="dismiss"))
    db.commit()
    assert client.get(f"/v1/passport/{a['id']}").json()["track_record"]["reports_upheld"] == 1
    client.delete(f"/v1/byoagent/agents/{a['id']}", headers=auth(o))
    doc = client.get(f"/v1/passport/{a['id']}").json()
    assert doc["status"] == "revoked" and doc["revocations"]["tokens_revoked"] == 1 and doc["permissions"]["scopes"] == []


def test_record_test_unknown_agent(db):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        api.record_test(db, "nope", "k", "n", "pass")


# ---------------------------------------------------------------- standing terms

OFFER = {"request_type": "dataset_question", "price_minor": 500, "response_hours": 48, "limits": {"max_per_week": 3}}


def test_terms_user_and_group(client, make_user, db):
    u, other = make_user(), make_user()
    g = core_groups.create_group(db, "G", u.id, [other.id])
    db.commit()
    assert client.put(f"/v1/passport/terms/user/{u.id}", json={"offers": [OFFER]}, headers=auth(other)).status_code == 404
    assert client.put(f"/v1/passport/terms/user/{u.id}", json={"offers": [OFFER]}, headers=auth(u)).status_code == 200
    assert client.put(f"/v1/passport/terms/group/{g.id}", json={"offers": [OFFER]}, headers=auth(other)).status_code == 403  # not admin
    assert client.put(f"/v1/passport/terms/group/{g.id}", json={"offers": [{**OFFER, "price_minor": 0}]}, headers=auth(u)).status_code == 200
    assert client.get(f"/v1/passport/terms/user/{u.id}", headers=auth(other)).json()["offers"][0]["price_minor"] == 500
    for bad in ({"request_type": ""}, {**OFFER, "price_minor": -1}, {**OFFER, "price_minor": 1.5}, {**OFFER, "response_hours": 0}):
        assert client.put(f"/v1/passport/terms/user/{u.id}", json={"offers": [bad]}, headers=auth(u)).status_code == 400
    assert client.delete(f"/v1/passport/terms/user/{u.id}", headers=auth(u)).status_code == 204
    assert client.get(f"/v1/passport/terms/user/{u.id}", headers=auth(other)).status_code == 404


def test_terms_mcp_tool_and_block(client, make_user, monkeypatch):
    u, o = make_user(), make_user()
    client.put(f"/v1/passport/terms/user/{u.id}", json={"offers": [OFFER]}, headers=auth(u))
    _, t = mkagent(client, o, ["terms.read"])

    def call(args):
        r = client.post("/v1/byoagent/mcp", headers={"Authorization": f"Bearer {t['token']}"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_standing_terms", "arguments": args}})
        return r.json()["result"]
    assert call({"user_id": u.id})["structuredContent"]["terms"]["offers"][0]["request_type"] == "dataset_question"
    assert call({"user_id": o.id})["isError"]
    from agora.modules.moderation import api as mod
    monkeypatch.setattr(mod, "is_blocked", lambda db, a, b: True)
    assert call({"user_id": u.id})["isError"]


# ---------------------------------------------------------------- allowance

def spend(db, a, amt, purpose="data", cp="cp1", **kw):
    out = api.authorize_spend(db, a["id"], amt, purpose, cp, **kw)
    db.commit()  # visible to the app's own sessions, and no row lock left behind (Postgres)
    return out


def test_allowance_basic_and_validation(client, make_user, db):
    o, other = make_user(), make_user()
    a, _ = mkagent(client, o)
    assert client.put(f"/v1/passport/agents/{a['id']}/allowance", headers=auth(other),
                      json={"per_tx_minor": 1, "per_day_minor": 1, "per_month_minor": 1}).status_code == 404
    for bad in ({"per_tx_minor": -1, "per_day_minor": 1, "per_month_minor": 1}, {"per_tx_minor": 5, "per_day_minor": 1, "per_month_minor": 9}):
        assert client.put(f"/v1/passport/agents/{a['id']}/allowance", headers=auth(o), json=bad).status_code in (400, 422)
    assert client.put(f"/v1/passport/agents/{a['id']}/allowance", headers=auth(a["user_id"] and o), json={"per_tx_minor": 1, "per_day_minor": 1, "per_month_minor": 1}).status_code == 200
    # the agent itself can never change its allowance
    bot_hdr = {"Authorization": "Bearer dev:" + a["user_id"]}
    assert client.put(f"/v1/passport/agents/{a['id']}/allowance", headers=bot_hdr, json={"per_tx_minor": 9, "per_day_minor": 9, "per_month_minor": 9}).status_code == 403


def test_no_allowance_needs_human(client, make_user, db):
    o = make_user()
    a, _ = mkagent(client, o)
    r = spend(db, a, 100)
    assert r["allowed"] is False and r["needs_human"] and r["approval_id"]
    assert spend(db, a, 100)["approval_id"] == r["approval_id"]  # deduplicated
    ap = client.get("/v1/byoagent/approvals", headers=auth(o)).json()
    assert ap[0]["action"] == "spend" and ap[0]["payload"]["amount_minor"] == 100 and len(ap) == 1


def test_within_limits_and_windows(client, make_user, db):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a, tx=1000, day=2000, month=3000)
    r1 = spend(db, a, 1000)
    assert r1["allowed"] and r1["spend_id"]
    assert spend(db, a, 1000)["allowed"]
    r3 = spend(db, a, 1)  # day is full
    assert not r3["allowed"] and r3["needs_human"] and "daily" in r3["reason"]
    # roll the two spends to yesterday: day resets, month still counts
    from datetime import timedelta
    day0 = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = day0 - timedelta(seconds=1)
    for rec in db.query(SpendRecord):
        rec.created_at = yesterday
    db.flush()
    if yesterday.month == utcnow().month:
        assert spend(db, a, 1000)["allowed"]  # 2000 + 1000 = 3000 month: exactly at the limit
        assert "monthly" in spend(db, a, 1)["reason"] or "daily" in spend(db, a, 1)["reason"]
        assert not spend(db, a, 1)["allowed"]
    # at month start everything older than the month no longer counts
    for rec in db.query(SpendRecord):
        rec.created_at = day0.replace(day=1) - timedelta(days=1)
    db.flush()
    assert spend(db, a, 1000)["allowed"]


def test_per_tx_purpose_counterparty(client, make_user, db):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a, tx=500, day=5000, month=9000, purposes=["data"], cps=["good"])
    assert "per-transaction" in spend(db, a, 501, cp="good")["reason"]
    assert "purpose" in spend(db, a, 10, purpose="gambling", cp="good")["reason"]
    assert "counterparty" in spend(db, a, 10, cp="evil")["reason"]
    assert spend(db, a, 10, cp="good")["allowed"]
    assert not spend(db, a, 10, cp=None)["allowed"]
    allow(client, o, a, tx=500, day=5000, month=9000, purposes=["data"], cps=None)
    assert spend(db, a, 10, cp="anyone")["allowed"]


@pytest.mark.parametrize("amt", [0, -1, -10**9, 10**13, 1.5, "100", None, True])
def test_bad_amounts_denied(client, make_user, db, amt):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a)
    r = spend(db, a, amt)
    assert r["allowed"] is False and r["needs_human"] is False
    assert db.query(SpendRecord).count() == 0


def test_negative_cannot_replenish_window(client, make_user, db):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a, tx=1000, day=1000, month=1000)
    assert spend(db, a, 1000)["allowed"]
    assert not spend(db, a, -500)["allowed"]
    assert not spend(db, a, 1)["allowed"]


def test_rapid_sequential_reservations_never_exceed(client, make_user, db):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a, tx=100, day=1000, month=1000)
    results = [spend(db, a, 100)["allowed"] for _ in range(25)]
    assert sum(results) == 10
    assert sum(r.amount_minor for r in db.query(SpendRecord)) == 1000


def test_threads_cannot_overspend(client, make_user, db, tmp_path):
    """Two sessions on a file database: the reservation and the check share one transaction per call."""
    from sqlalchemy.orm import sessionmaker

    from agora.core import db as core_db
    engine = core_db.make_engine(f"sqlite+pysqlite:///{tmp_path}/t.db")
    core_db.Base.metadata.create_all(engine)
    S = sessionmaker(engine, expire_on_commit=False)
    from agora.core.models import User
    from agora.modules.byoagent.models import ByoAgent
    with S() as s:
        s.add(User(id="owner", display_name="o"))
        s.add(ByoAgent(id="ag", user_id="u", owner_id="owner", name="n"))
        s.commit()
        api.allowance.set_allowance(s, "owner", "ag", per_tx_minor=100, per_day_minor=300, per_month_minor=300, purposes=["data"])
        s.commit()
    import threading
    out: list[bool] = []

    def worker():
        for _ in range(6):
            with S() as s:
                try:
                    r = api.authorize_spend(s, "ag", 100, "data", "c")
                    s.commit()
                    out.append(r["allowed"])
                except Exception:  # noqa: BLE001 - sqlite lock contention counts as not allowed
                    s.rollback()
                    out.append(False)
    ts = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with S() as s:
        assert sum(r.amount_minor for r in s.query(SpendRecord)) <= 300
    assert sum(out) <= 3
    engine.dispose()


def test_release_and_approval_flow(client, make_user, db):
    o, other = make_user(), make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a, tx=100, day=100, month=100)
    r = spend(db, a, 100)
    assert not spend(db, a, 100)["allowed"]
    assert api.release_spend(db, r["spend_id"]) and not api.release_spend(db, r["spend_id"])
    assert spend(db, a, 100)["allowed"]
    big = spend(db, a, 5000)
    assert big["needs_human"]
    db.commit()
    assert not spend(db, a, 5000, approval_id=big["approval_id"])["allowed"]  # still pending
    assert client.post(f"/v1/byoagent/approvals/{big['approval_id']}/approve", headers=auth(other)).status_code == 404
    client.post(f"/v1/byoagent/approvals/{big['approval_id']}/approve", headers=auth(o))
    db.expire_all()
    assert not spend(db, a, 6000, approval_id=big["approval_id"])["allowed"]  # different amount
    ok = spend(db, a, 5000, approval_id=big["approval_id"])
    assert ok["allowed"] and not ok["needs_human"]
    assert "already used" in spend(db, a, 5000, approval_id=big["approval_id"])["reason"]


def test_revoked_or_unknown_agent_and_blocked_counterparty(client, make_user, db, monkeypatch):
    o = make_user()
    a, _ = mkagent(client, o)
    allow(client, o, a)
    assert not api.authorize_spend(db, "nope", 10, "data", "c")["allowed"]
    from agora.modules.moderation import api as mod
    monkeypatch.setattr(mod, "is_blocked", lambda db, x, y: True)
    r = spend(db, a, 10)
    assert not r["allowed"] and not r["needs_human"]
    monkeypatch.undo()
    client.delete(f"/v1/byoagent/agents/{a['id']}", headers=auth(o))
    assert not spend(db, a, 10)["allowed"]
