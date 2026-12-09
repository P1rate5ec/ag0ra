"""Cross-module wiring for external agents: decoy agent tokens trip the tripwire at MCP/A2A, staff-level revoke,
the tripwire revoking an attributable BYO agent, and the owner's "disconnect app"."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from agora.core import groups as core_groups
from agora.core.models import User
from agora.modules.byoagent import api as byo
from agora.modules.byoagent.models import AgentGroupGrant, ByoAgent, ByoToken, OAuthGrant, OAuthRefresh
from agora.modules.tripwire import api as tw
from agora.modules.tripwire import honeytokens
from agora.modules.tripwire.models import TripwireHit
from tests.byoagent.test_byoagent import grant, mk, rpc
from tests.byoagent.test_oauth import connect, mcp
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("AGORA_KILL_SWITCHES", raising=False)
    monkeypatch.delenv("AGORA_TRIPWIRE_AUTOFREEZE", raising=False)


def _hits(db) -> list[TripwireHit]:
    db.expire_all()
    return list(db.execute(select(TripwireHit)).scalars())


# ---------------------------------------------------------------- 1. decoy agt_ token at MCP / A2A

def test_decoy_agent_token_at_mcp_is_401_records_hit_and_freezes(client, db, make_user):
    admin = make_user("Admin", is_admin=True)
    _, secret = honeytokens.mint(db, "agent_token", "fake .env in staging repo", admin.id)
    db.commit()
    decoy = secret["token"]
    r = client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                    headers={"Authorization": f"Bearer {decoy}", "User-Agent": "evil/1.0"})
    assert r.status_code == 401 and 'error="invalid_token"' in r.headers["www-authenticate"]
    hits = _hits(db)
    assert len(hits) == 1 and hits[0].path == "/v1/byoagent/mcp" and hits[0].user_agent == "evil/1.0"
    assert sorted(hits[0].response["frozen"]) == ["agent_grants", "agents", "exports"]  # N15: agents too
    assert tw.switch_on(db, "agent_grants") and tw.switch_on(db, "exports")
    assert decoy not in str([hits[0].path, hits[0].response])


def test_decoy_agent_token_at_a2a_records_hit(client, db, make_user):
    admin = make_user("Admin", is_admin=True)
    _, secret = honeytokens.mint(db, "agent_token", "wiki page", admin.id)
    db.commit()
    r = client.post("/v1/byoagent/a2a/some-agent", json={"jsonrpc": "2.0", "id": 1, "method": "GetTask"},
                    headers={"Authorization": f"Bearer {secret['token']}"})
    assert r.status_code == 401 and len(_hits(db)) == 1


def test_unknown_non_decoy_agent_token_records_nothing(client, db):
    r = client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                    headers={"Authorization": "Bearer agt_not-a-real-token"})
    assert r.status_code == 401 and _hits(db) == []


def test_valid_agent_token_path_does_no_tripwire_work(client, make_user, monkeypatch):
    def fail(*a, **k):
        raise AssertionError("tripwire touched on the happy path")

    monkeypatch.setattr(honeytokens, "check_presented_token", fail)
    monkeypatch.setattr(honeytokens, "looks_like_decoy", fail)
    _, t = mk(client, make_user())
    assert rpc(client, t["token"], "ping").status_code == 200


# ---------------------------------------------------------------- 2. byoagent.api.revoke_agent and the tripwire

def test_staff_revoke_agent_revokes_tokens_oauth_and_group_grants(client, db, make_user):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    g = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner.id)).scalar_one()
    group = core_groups.create_group(db, "lab", owner.id, ai_policy="post")
    db.commit()
    assert grant(client, owner, g.agent_id, group.id, ["read"]).status_code == 201
    agent = db.get(ByoAgent, g.agent_id)
    assert byo.revoke_agent(db, agent.user_id, "incident 42", actor_id="staff-1") is True  # by users.id works too
    db.commit()
    db.expire_all()
    assert db.get(ByoAgent, g.agent_id).status == "revoked" and db.get(User, agent.user_id).status == "deleted"
    assert db.get(OAuthGrant, g.id).revoked_at is not None
    assert all(t.revoked_at for t in db.execute(select(ByoToken).where(ByoToken.agent_id == agent.id)).scalars())
    assert all(r.revoked_at for r in db.execute(select(OAuthRefresh).where(OAuthRefresh.agent_id == agent.id)).scalars())
    gg = db.execute(select(AgentGroupGrant).where(AgentGroupGrant.agent_id == agent.id)).scalars().all()
    assert gg and all(x.revoked_at and x.revoked_by == "staff-1" for x in gg)
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    r = client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                                      "client_id": cid})
    assert r.status_code == 400
    assert byo.revoke_agent(db, agent.id, "again") is True  # idempotent
    assert byo.revoke_agent(db, "no-such-agent", "x") is False


def test_tripwire_hit_attributable_to_byo_agent_revokes_it(client, db, make_user):
    admin, owner = make_user("Admin", is_admin=True), make_user()
    a, t = mk(client, owner)
    _, secret = honeytokens.mint(db, "api_key", "s3 bucket README", admin.id)
    db.commit()
    assert tw.check_presented_token(db, secret["token"], {"agent_id": a["id"]}) is True
    db.commit()
    hit = _hits(db)[0]
    assert hit.response["agent"] == {"agent_id": a["id"], "revoked": True}
    assert db.get(ByoAgent, a["id"]).status == "revoked"
    assert rpc(client, t["token"], "ping").status_code == 401


def test_tripwire_hit_with_unknown_agent_keeps_recommendation(db, make_user):
    admin = make_user("Admin", is_admin=True)
    _, secret = honeytokens.mint(db, "api_key", "x", admin.id)
    assert tw.check_presented_token(db, secret["token"], {"agent_id": "ghost"}) is True
    agent = _hits(db)[0].response["agent"]
    assert agent["revoked"] is False and "recommendation" in agent


# ---------------------------------------------------------------- 3. owner "disconnect app"

def test_owner_disconnects_app(client, db, make_user):
    owner, other = make_user(), make_user()
    bot = make_user(is_agent=True)
    cid, tok, _, _ = connect(client, owner)
    conns = client.get("/v1/byoagent/connections", headers=auth(owner)).json()
    assert len(conns) == 1
    gid = conns[0]["grant_id"]
    assert client.delete(f"/v1/byoagent/connections/{gid}", headers=auth(other)).status_code == 404
    assert client.delete(f"/v1/byoagent/connections/{gid}", headers=auth(bot)).status_code == 403
    assert mcp(client, tok["access_token"], "ping").status_code == 200
    r = client.delete(f"/v1/byoagent/connections/{gid}", headers=auth(owner))
    assert r.status_code == 200 and r.json()["revoked_at"]
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    r = client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                                      "client_id": cid})
    assert r.status_code == 400
    assert client.get("/v1/byoagent/connections", headers=auth(owner)).json() == []
    assert client.delete(f"/v1/byoagent/connections/{gid}", headers=auth(owner)).status_code == 200  # idempotent
    # reconnecting works and starts a fresh agent identity
    _, tok2, _, _ = connect(client, owner, client_id=cid)
    assert mcp(client, tok2["access_token"], "ping").status_code == 200


def test_request_session_released_before_tripwire_session_opens(monkeypatch):
    """A rejected token must not hold the request's pooled connection while the tripwire opens its own session."""
    from unittest.mock import MagicMock

    from fastapi import HTTPException

    from agora.modules.byoagent import router as byo_router
    from agora.modules.byoagent import service as byo_service

    order: list[str] = []
    db = MagicMock()
    db.rollback.side_effect = lambda: order.append("request-rollback")
    monkeypatch.setattr(byo_service, "authenticate", lambda d, t: order.append("authenticate"))
    monkeypatch.setattr(byo_router, "session_factory", lambda: (lambda: order.append("tripwire-session") or MagicMock()))
    monkeypatch.setattr(tw, "looks_like_decoy", lambda t: True)
    monkeypatch.setattr(tw, "check_presented_token", lambda s, t, c: None)
    with pytest.raises(HTTPException) as e:
        byo_router.get_agent_principal(MagicMock(client=None), "Bearer agt_decoy", db)
    assert e.value.status_code == 401
    assert order == ["authenticate", "request-rollback", "tripwire-session"]
