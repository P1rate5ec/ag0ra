import pytest
from sqlalchemy import select

from agora.core import auth as core_auth
from agora.core.models import EventLog
from agora.modules.tripwire import api
from agora.modules.tripwire.models import TripwireHit, TripwireHoneytoken
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _payments_on(monkeypatch):
    """These tests present tokens on a payments route and expect its 401; at launch that module is off and the route
    answers 404, while the hit is still recorded (tests/release/test_enforcement.py)."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    monkeypatch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")


@pytest.fixture(autouse=True)
def _no_jwks(monkeypatch):
    def boom(token):
        raise ValueError("not a valid JWT")

    monkeypatch.setattr(core_auth, "decode_token", boom)


def _mint(client, admin, kind="agent_token", placement="fake .env in staging repo"):
    r = client.post("/v1/tripwire/honeytokens", json={"kind": kind, "placement": placement}, headers=auth(admin))
    assert r.status_code == 201, r.text
    return r.json()


def test_mint_returns_secret_once_and_stores_only_hash(client, db, admin):
    out = _mint(client, admin)
    tok = out["secret"]["token"]
    assert tok.startswith("agt_") and len(tok) == 4 + 43
    row = db.get(TripwireHoneytoken, out["id"])
    assert row.token_hash != tok and len(row.token_hash) == 64 and tok not in row.prefix + row.token_hash
    listed = client.get("/v1/tripwire/honeytokens", headers=auth(admin)).json()
    assert listed[0]["id"] == out["id"] and "secret" not in listed[0] and tok not in str(listed)
    events = db.execute(select(EventLog)).scalars().all()
    assert tok not in str([e.payload for e in events])


def test_other_kinds_are_realistic(client, admin):
    assert _mint(client, admin, "s3_key")["secret"]["access_key_id"].startswith("AKIA")
    assert _mint(client, admin, "webhook_secret")["secret"]["token"].startswith("whsec_")
    assert _mint(client, admin, "api_key")["secret"]["token"].startswith("agk_")
    ssh = _mint(client, admin, "ssh_key")["secret"]
    assert ssh["private_key"].startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    assert ssh["public_key"].startswith("ssh-ed25519 ")


def test_mint_needs_admin_human(client, make_user):
    user, bot = make_user("U"), make_user("Bot", is_agent=True, is_admin=True)
    body = {"kind": "agent_token", "placement": "x"}
    assert client.post("/v1/tripwire/honeytokens", json=body, headers=auth(user)).status_code == 403
    assert client.post("/v1/tripwire/honeytokens", json=body, headers=auth(bot)).status_code == 403
    assert client.get("/v1/tripwire/honeytokens", headers=auth(user)).status_code == 403
    assert client.get("/v1/tripwire/hits", headers=auth(bot)).status_code == 403


def test_presenting_honeytoken_fails_auth_records_hit_and_freezes(client, db, admin):
    tok = _mint(client, admin)["secret"]["token"]
    r = client.get("/v1/payments/me/wallet", headers={"Authorization": f"Bearer {tok}", "User-Agent": "curl/8.0"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid token"
    db.expire_all()
    hits = db.execute(select(TripwireHit)).scalars().all()
    assert len(hits) == 1
    h = hits[0]
    assert h.path == "/v1/payments/me/wallet" and h.user_agent == "curl/8.0" and h.placement.startswith("fake .env")
    assert tok not in str([h.path, h.user_agent, h.ip_prefix, h.ip_hash, h.response])
    assert sorted(h.response["frozen"]) == ["agent_grants", "agents", "exports"]
    assert api.switch_on(db, "agent_grants") and api.switch_on(db, "exports") and not api.switch_on(db, "payments")
    types = [e.type for e in db.execute(select(EventLog)).scalars()]
    assert "tripwire.hit" in types
    from agora.modules.notifications.models import NotificationItem  # event_log keeps only user_id/kind now
    notes = [{"user_id": n.user_id, "kind": n.kind, "title": n.title, "data": n.data} for n in db.query(NotificationItem)]
    assert any(n["kind"] == "tripwire.hit" and n["data"]["priority"] == "high" and n["user_id"] == admin.id for n in notes)
    assert tok not in str(notes)
    hits_api = client.get("/v1/tripwire/hits", headers=auth(admin)).json()
    assert hits_api[0]["id"] == h.id


def test_autofreeze_can_be_disabled(client, db, admin, monkeypatch):
    monkeypatch.setenv("AGORA_TRIPWIRE_AUTOFREEZE", "0")
    tok = _mint(client, admin)["secret"]["token"]
    assert client.get("/v1/tripwire/switches", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    db.expire_all()
    assert db.execute(select(TripwireHit)).scalars().first().response["frozen"] == []
    assert not api.switch_on(db, "exports")


def test_unknown_tokens_record_no_hit(client, db, admin):
    _mint(client, admin)
    for bad in ("agt_" + "x" * 43, "eyJhbGciOiJSUzI1NiJ9.e30.sig", "garbage", "AKIAAAAAAAAAAAAAAAAA"):
        assert client.get("/v1/payments/me/wallet", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    db.expire_all()
    assert db.execute(select(TripwireHit)).scalars().all() == []
    assert not api.switch_on(db, "exports")


def test_retired_token_no_longer_fires(client, db, admin):
    out = _mint(client, admin)
    client.post(f"/v1/tripwire/honeytokens/{out['id']}/retire", headers=auth(admin))
    assert api.check_presented_token(db, out["secret"]["token"], {}) is False


def test_valid_dev_token_path_does_no_tripwire_work(client, admin, monkeypatch):
    from agora.modules.tripwire import honeytokens

    def fail(*a, **k):
        raise AssertionError("tripwire touched on the happy path")

    monkeypatch.setattr(honeytokens, "check_presented_token", fail)
    assert client.get("/v1/tripwire/switches", headers=auth(admin)).status_code == 200


def test_attributable_agent_without_revoke_api_gets_recommendation(db, admin):
    _, secret = __import__("agora.modules.tripwire.honeytokens", fromlist=["mint"]).mint(db, "api_key", "wiki page", admin.id)
    assert api.check_presented_token(db, secret["token"], {"agent_id": "a1", "user_id": "u1", "ip": "203.0.113.77"})
    h = db.execute(select(TripwireHit)).scalars().one()
    assert h.ip_prefix == "203.0.113.0/24" and h.ip_hash and "203.0.113.77" not in h.ip_hash
    agent = h.response["agent"]
    assert agent["agent_id"] == "a1" and (agent["revoked"] or "recommendation" in agent)


def test_ssh_key_matches_despite_whitespace(db, admin):
    from agora.modules.tripwire import honeytokens

    _, secret = honeytokens.mint(db, "ssh_key", "honeypot host ~/.ssh", admin.id)
    reflowed = secret["private_key"].replace("\n", "\r\n") + "\n\n"
    assert api.check_presented_token(db, reflowed, {}) is True
