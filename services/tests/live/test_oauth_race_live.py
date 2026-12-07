"""Concurrent one-time code exchange and refresh rotation against a real Postgres (row locks, READ COMMITTED).
Skipped unless AGORA_LIVE_OAUTH_DB_URL points at a THROWAWAY Postgres database (tables are created there with
create_all), e.g. postgresql+psycopg://postgres@/agora_race?host=/tmp/pg&port=5432.

N threads, each with its own Session/connection, wait on a barrier and then all try to consume the same code (or the
same refresh token): exactly one may get tokens.
"""
from __future__ import annotations

import os
import threading
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from agora.core import db as core_db
from agora.core.models import User
from agora.modules.byoagent import oauth
from agora.modules.byoagent.models import OAuthRefresh
from tests.byoagent.test_oauth import CLAUDE_CB, MCP, pkce

DB_URL = os.environ.get("AGORA_LIVE_OAUTH_DB_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="needs a throwaway Postgres (AGORA_LIVE_OAUTH_DB_URL)")
N = 8


@pytest.fixture
def pg():
    engine = core_db.make_engine(DB_URL)
    assert engine.dialect.name == "postgresql"
    core_db.Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _code(factory) -> tuple[str, str, str]:
    with factory() as s:
        owner = User(display_name="Race", status="active", adult_confirmed=True)
        s.add(owner)
        s.flush()
        c = oauth.register_client(s, {"client_name": "Race", "redirect_uris": [CLAUDE_CB]})
        verifier, challenge = pkce()
        _, req = oauth.start_authorization(s, {"client_id": c.client_id, "redirect_uri": CLAUDE_CB, "response_type": "code",
                                               "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})
        code = parse_qs(urlparse(oauth.approve(s, owner.id, req.id, None)).query)["code"][0]
        s.commit()
        return c.client_id, code, verifier


def _race(factory, fn, form) -> list[object]:
    barrier, results, lock = threading.Barrier(N), [], threading.Lock()

    def worker() -> None:
        s = factory()
        try:
            barrier.wait()
            try:
                out: object = fn(s, dict(form))
            except oauth.OAuthError as e:
                out = e
            s.commit()  # losers commit too, like the route does (code burn / family revocation must stick)
        finally:
            s.close()
        with lock:
            results.append(out)

    threads = [threading.Thread(target=worker) for _ in range(N)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


def test_concurrent_code_exchange_exactly_one_wins(pg):
    cid, code, verifier = _code(pg)
    results = _race(pg, oauth.exchange_code, {"code": code, "client_id": cid, "code_verifier": verifier})
    wins = [r for r in results if isinstance(r, dict)]
    assert len(results) == N and len(wins) == 1, results
    with pg() as s:
        fam = s.execute(select(OAuthRefresh.family_id).where(OAuthRefresh.client_id == cid)).scalars().all()
        assert len(fam) == 1


def test_concurrent_refresh_exactly_one_wins_and_family_dies(pg):
    cid, code, verifier = _code(pg)
    with pg() as s:
        tok = oauth.exchange_code(s, {"code": code, "client_id": cid, "code_verifier": verifier})
        s.commit()
    results = _race(pg, oauth.refresh, {"refresh_token": tok["refresh_token"], "client_id": cid})
    wins = [r for r in results if isinstance(r, dict)]
    assert len(results) == N and len(wins) == 1, results
    with pg() as s:  # the losers were replays: the whole family, including the winner's new token, is revoked
        live = s.execute(select(func.count(OAuthRefresh.id)).where(OAuthRefresh.client_id == cid,
                                                                   OAuthRefresh.revoked_at.is_(None))).scalar_one()
        assert live == 0
