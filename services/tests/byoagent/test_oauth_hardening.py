"""OAuth hardening: consent reduction really reduces privilege (grant versions), and one-time codes / refresh rotation
are consumed atomically (no check-then-write), including an interleaving of two Sessions on a file-backed SQLite DB."""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from agora.core import db as core_db
from agora.core.models import User
from agora.modules.byoagent import oauth, service
from agora.modules.byoagent.models import ByoToken, OAuthGrant, OAuthRefresh, OAuthRequest
from tests.byoagent.test_oauth import CLAUDE_CB, MCP, connect, mcp, pkce


def _refresh(client, cid, rt):
    return client.post("/v1/byoagent/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid})


def _tools(client, token) -> set[str]:
    return {t["name"] for t in mcp(client, token).json()["result"]["tools"]}


def test_narrowing_consent_kills_old_access_and_refresh_tokens(client, make_user):
    owner = make_user()
    cid, tok1, _, _ = connect(client, owner)
    assert "groups.read" in tok1["scope"].split() and mcp(client, tok1["access_token"], "ping").status_code == 200
    _, tok2, _, _ = connect(client, owner, client_id=cid, scopes=["people.search"])
    assert tok2["scope"] == "people.search"
    assert mcp(client, tok1["access_token"], "ping").status_code == 401  # old access token: old grant version
    r = _refresh(client, cid, tok1["refresh_token"])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"  # old refresh family revoked
    assert mcp(client, tok2["access_token"], "ping").status_code == 200
    # refreshing the new token can never widen back to the old scopes
    r = _refresh(client, cid, tok2["refresh_token"])
    assert r.status_code == 200 and r.json()["scope"] == "people.search"


def test_effective_scopes_are_token_scopes_intersected_with_current_grant(client, make_user, db):
    owner = make_user()
    _, tok, _, _ = connect(client, owner)
    grant = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner.id)).scalar_one()
    grant.scopes = ["people.search", "groups.post"]  # narrowed out of band, version unchanged
    db.commit()
    p = service.authenticate(db, tok["access_token"])
    assert p is not None and p.scopes == frozenset({"people.search"})  # groups.post was never in the token
    grant.scopes = ["groups.post"]
    db.commit()
    assert service.authenticate(db, tok["access_token"]) is None  # nothing left in common


def test_revoked_grant_stops_tokens_and_refresh_and_can_be_renewed(client, make_user, db):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    grant = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner.id)).scalar_one()
    v = grant.version
    oauth.revoke_grant(db, grant)
    db.commit()
    assert grant.version == v + 1 and grant.revoked_at is not None
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    assert _refresh(client, cid, tok["refresh_token"]).json()["error"] == "invalid_grant"
    _, tok2, _, _ = connect(client, owner, client_id=cid)  # fresh consent renews the grant
    assert mcp(client, tok2["access_token"], "ping").status_code == 200


def test_version_mismatch_alone_blocks_refresh(client, make_user, db):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    grant = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner.id)).scalar_one()
    grant.version += 1  # e.g. another node bumped it; tokens were not explicitly revoked
    db.commit()
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    assert _refresh(client, cid, tok["refresh_token"]).json()["error"] == "invalid_grant"


def test_double_code_exchange_fails_and_revokes_what_the_code_issued(client, make_user):
    owner = make_user()
    cid, tok, code, verifier = connect(client, owner)
    again = client.post("/v1/byoagent/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid,
                                                          "redirect_uri": CLAUDE_CB, "code_verifier": verifier, "resource": MCP})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert mcp(client, tok["access_token"], "ping").status_code == 401
    assert _refresh(client, cid, tok["refresh_token"]).status_code == 400


def test_double_refresh_fails_and_kills_family(client, make_user):
    owner = make_user()
    cid, tok, _, _ = connect(client, owner)
    first = _refresh(client, cid, tok["refresh_token"])
    assert first.status_code == 200
    second = _refresh(client, cid, tok["refresh_token"])
    assert second.status_code == 400 and second.json()["error"] == "invalid_grant"
    assert mcp(client, first.json()["access_token"], "ping").status_code == 401
    assert _refresh(client, cid, first.json()["refresh_token"]).status_code == 400


def test_pkce_s256_only_exact_redirect_short_codes_hashed_storage(client, make_user, db):
    owner = make_user()
    _cid, tok, code, _ = connect(client, owner)
    req = db.execute(select(OAuthRequest).where(OAuthRequest.owner_id == owner.id)).scalar_one()
    assert req.code_hash == service._hash(code) and code not in str(req.__dict__)
    assert oauth.CODE_TTL.total_seconds() <= 600
    rt = db.execute(select(OAuthRefresh)).scalars().first()
    assert rt.token_hash == service._hash(tok["refresh_token"])
    at = db.execute(select(ByoToken).where(ByoToken.id == rt.access_token_id)).scalar_one()
    assert at.token_hash == service._hash(tok["access_token"])
    assert not oauth.redirect_matches([CLAUDE_CB], CLAUDE_CB + "/x") and not oauth.redirect_matches([CLAUDE_CB], CLAUDE_CB + "?a=1")
    assert not oauth._pkce_ok("x" * 50, "x" * 50)  # "plain" (verifier == challenge) is not accepted


# ---------------------------------------------------------------- two Sessions interleaved on one file-backed SQLite DB

@pytest.fixture
def file_db(tmp_path):
    engine = core_db.make_engine(f"sqlite+pysqlite:///{tmp_path / 'race.db'}")
    core_db.Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _approved_code(s: Session) -> tuple[str, str, str]:
    owner = User(display_name="Ana", status="active", adult_confirmed=True)
    s.add(owner)
    s.flush()
    c = oauth.register_client(s, {"client_name": "App", "redirect_uris": [CLAUDE_CB]})
    verifier, challenge = pkce()
    _, req = oauth.start_authorization(s, {"client_id": c.client_id, "redirect_uri": CLAUDE_CB, "response_type": "code",
                                           "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})
    code = parse_qs(urlparse(oauth.approve(s, owner.id, req.id, None)).query)["code"][0]
    s.commit()
    return c.client_id, code, verifier


def test_interleaved_code_exchange_exactly_one_wins(file_db):
    with file_db() as setup:
        cid, code, verifier = _approved_code(setup)
    form = {"code": code, "client_id": cid, "redirect_uri": CLAUDE_CB, "code_verifier": verifier}
    a, b = file_db(), file_db()
    try:
        # both read the approved code first (the old check-then-write code would let both through)
        # keep strong refs: the identity map is weak, and a stale in-memory "approved" row is exactly the race
        held = [s.execute(select(OAuthRequest).where(OAuthRequest.code_hash == service._hash(code))).scalar_one() for s in (a, b)]
        assert all(r.status == "approved" for r in held)
        out = oauth.exchange_code(a, form)
        a.commit()
        with pytest.raises(oauth.OAuthError):
            oauth.exchange_code(b, form)
        b.commit()
    finally:
        a.close()
        b.close()
    with file_db() as s:
        assert s.execute(select(func.count(OAuthRefresh.id))).scalar_one() == 1
        assert service.authenticate(s, out["access_token"]) is None  # the replay revoked what the code issued


def test_interleaved_refresh_exactly_one_wins_and_family_dies(file_db):
    with file_db() as setup:
        cid, code, verifier = _approved_code(setup)
        tok = oauth.exchange_code(setup, {"code": code, "client_id": cid, "code_verifier": verifier})
        setup.commit()
    form = {"refresh_token": tok["refresh_token"], "client_id": cid}
    a, b = file_db(), file_db()
    try:
        held = [s.execute(select(OAuthRefresh)).scalar_one() for s in (a, b)]  # both saw it unused
        assert all(r.used_at is None for r in held)
        won = oauth.refresh(a, form)
        a.commit()
        with pytest.raises(oauth.OAuthError):
            oauth.refresh(b, form)
        b.commit()
    finally:
        a.close()
        b.close()
    with file_db() as s:
        assert s.execute(select(func.count(OAuthRefresh.id)).where(OAuthRefresh.revoked_at.is_(None))).scalar_one() == 0
        assert service.authenticate(s, won["access_token"]) is None
