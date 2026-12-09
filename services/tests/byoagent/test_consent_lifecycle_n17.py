"""Third-pass audit N17 (PoCs F5, F7, F8): "Connect your AI" consent phishing, and AI that kept running for
deactivated accounts. Also the N9 consent filter on an outside AI's group reads. SQLite, fake CIMD fetcher, fake chat."""
from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

import pytest

from agora.core import groups as core_groups
from agora.core.models import User
from agora.modules.byoagent import service
from agora.modules.byoagent.models import ByoAgent, OAuthGrant
from tests.agents.chat_helpers import post
from tests.byoagent.test_byoagent import call, grant, mk
from tests.byoagent.test_oauth import CIMD_URL, CLAUDE_CB, _fake_cimd, authorize, connect, mcp, pkce, register  # noqa: F401
from tests.byoagent.test_oauth_hardening import _refresh
from tests.conftest import auth


def _consent(client, owner, client_id, redirect=CLAUDE_CB) -> dict:
    _, challenge = pkce()
    r = authorize(client, client_id, challenge, redirect)
    assert r.status_code == 302, r.text
    req_id = parse_qs(urlparse(r.headers["location"]).query)["request"][0]
    d = client.get(f"/v1/byoagent/oauth/requests/{req_id}", headers=auth(owner))
    assert d.status_code == 200, d.text
    return d.json()


def test_deactivated_owner_agent_stops_and_grants_are_revoked(client, make_user, db, chat):
    """PoC F5: after deactivation the agent still read the group (and could refresh for 30 days)."""
    o, other = make_user(), make_user()
    g = core_groups.create_group(db, "G", other.id, [o.id], ai_policy="read")
    db.commit()
    a, t = mk(client, o, scopes=["groups.read"])
    assert grant(client, o, a["id"], g.id, ("read",)).status_code == 201
    cid, tok, _, _ = connect(client, o)
    assert client.post("/v1/account/deactivate", headers=auth(o)).status_code == 200
    db.expire_all()
    assert db.get(User, o.id).status == "deactivated"
    r = client.post("/v1/byoagent/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                             "params": {"name": "read_group_messages", "arguments": {"group_id": g.id}}},
                    headers={"Authorization": f"Bearer {t['token']}"})
    assert r.status_code == 401
    assert mcp(client, tok["access_token"]).status_code == 401
    assert _refresh(client, cid, tok["refresh_token"]).status_code == 400
    assert all(x.status == "revoked" for x in db.query(ByoAgent).filter_by(owner_id=o.id))
    assert all(x.revoked_at is not None for x in db.query(OAuthGrant).filter_by(owner_id=o.id))


@pytest.mark.parametrize("status", ["deactivated", "pending_deletion", "banned"])
def test_authenticate_refuses_any_non_active_owner(make_user, db, status):
    o = make_user()
    agent = service.create_agent(db, o.id, "Helper")
    _, secret = service.issue_token(db, agent, ["groups.read"], 30)
    db.commit()
    assert service.authenticate(db, secret) is not None
    db.get(User, o.id).status = status  # even if no lifecycle event ran (missed or replayed later)
    db.commit()
    assert service.authenticate(db, secret) is None


def test_self_registered_app_is_labelled_unverified_with_where_it_returns(client, make_user):
    o = make_user()
    cid = register(client, uris=("https://evil.example/cb",), name="Claude")
    d = _consent(client, o, cid, "https://evil.example/cb")
    assert d["verified"] is False and d["client_kind"] == "dcr" and d["redirect_host"] == "evil.example"
    codes = {w["code"] for w in d["warnings"]}
    assert {"unverified", "new_app"} <= codes
    assert "connections.read" not in {s["scope"] for s in d["scopes"]}  # who you know is opt-in, not default
    assert "connections.read" in {s["scope"] for s in d["optional_scopes"]}


def test_metadata_document_app_shows_verified_domain(client, make_user, _fake_cimd):  # noqa: F811
    o = make_user()
    d = _consent(client, o, CIMD_URL, "http://127.0.0.1:5555/callback")
    assert d["verified"] is True and d["client_host"] == "claude.ai" and d["loopback"] is True
    assert "unverified" not in {w["code"] for w in d["warnings"]}


@pytest.mark.parametrize("name", ["Agora", "agora assistant", "AG0RA official", "Ag\u202eora"])
def test_apps_cannot_call_themselves_agora(client, name):
    r = client.post("/v1/byoagent/oauth/register", json={"client_name": name, "redirect_uris": ["https://x.example/cb"],
                                                          "token_endpoint_auth_method": "none"})
    assert r.status_code == 400 and "Agora" in r.text


def test_metadata_document_naming_itself_agora_is_shown_by_its_domain(client, make_user, _fake_cimd):  # noqa: F811
    evil = "https://evil.example/meta.json"
    _fake_cimd[evil] = {"client_id": evil, "client_name": "Agora Official", "token_endpoint_auth_method": "none",
                        "redirect_uris": ["https://evil.example/cb"]}
    d = _consent(client, make_user(), evil, "https://evil.example/cb")
    assert d["client_name"] == "evil.example"


def test_consent_is_never_automatic_even_for_a_connected_app(client, make_user):
    o = make_user()
    cid, _, _, _ = connect(client, o)
    _, challenge = pkce()
    r = authorize(client, cid, challenge)
    assert r.status_code == 302 and "/connect-ai/authorize?request=" in r.headers["location"]  # the consent screen
    assert "code=" not in r.headers["location"]


def test_outside_ai_reads_only_consented_messages_after_the_switch(client, make_user, db, chat):
    o, other = make_user("Owner"), make_user("Other")
    g = core_groups.create_group(db, "G", o.id, [other.id])  # humans-only first
    db.commit()
    post(chat, g.zulip_channel_id, "general", other, "OLD humans-only text", ts=time.time() - 60)
    assert client.put(f"/v1/groups/{g.id}/ai-policy", json={"ai_policy": "read"}, headers=auth(o)).status_code == 200
    post(chat, g.zulip_channel_id, "general", other, "NEW but sender never agreed", ts=time.time() + 1)
    from agora.modules.agents import runtime as rt

    rt.get_settings_row(db, o.id).ai_opt_in = True
    db.commit()
    post(chat, g.zulip_channel_id, "general", o, "NEW from the agreeing owner", ts=time.time() + 1)
    a, t = mk(client, o, scopes=["groups.read"])
    assert grant(client, o, a["id"], g.id, ("read",)).status_code == 201
    res = call(client, t["token"], "read_group_messages", {"group_id": g.id})
    text = str(res)
    assert "NEW from the agreeing owner" in text and "OLD humans-only" not in text and "never agreed" not in text
