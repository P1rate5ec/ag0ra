"""Shared fixtures. Each test gets a fresh in-memory SQLite database, fake bridges and a fake LLM."""
import os

os.environ.setdefault("AGORA_DEV_AUTH", "1")
os.environ.setdefault("AGORA_DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient

from agora.core import bridge, embeddings, llm
from agora.core import db as core_db
from agora.core.config import get_settings
from agora.core.models import User

# Set AGORA_TEST_DATABASE_URL=postgresql+psycopg://... to run the suite against Postgres (tables are created
# once per session and truncated between tests). Default: a fresh in-memory SQLite per test.
_PG_URL = os.environ.get("AGORA_TEST_DATABASE_URL", "")
_pg_engine = None
_pg_tables: set[str] = set()


def _test_engine():
    global _pg_engine, _pg_tables
    if not _PG_URL:
        engine = core_db.make_engine("sqlite+pysqlite:///:memory:")
        core_db.Base.metadata.create_all(engine)
        return engine
    if _pg_engine is None:
        _pg_engine = core_db.make_engine(_PG_URL)
        core_db.Base.metadata.drop_all(_pg_engine)
    if set(core_db.Base.metadata.tables) != _pg_tables:  # picks up tables of modules imported later
        core_db.Base.metadata.create_all(_pg_engine)
        _pg_tables = set(core_db.Base.metadata.tables)
    # DELETE (children first) is milliseconds on small tables; TRUNCATE of ~340 tables took ~10 s per test.
    with _pg_engine.begin() as conn:
        for t in reversed(core_db.Base.metadata.sorted_tables):
            conn.exec_driver_sql(f'DELETE FROM "{t.name}"')
    return _pg_engine


@pytest.fixture(autouse=True)
def _fresh_world():
    get_settings.cache_clear()
    from agora.main import load_modules

    load_modules()
    engine = _test_engine()
    core_db.set_engine(engine)
    bridge.set_bridges(bridge.FakeChatBridge(), bridge.FakeSocialBridge())
    llm.set_llm(llm.FakeLLM())
    embeddings.set_embedder(embeddings.HashingEmbedder(256))
    yield
    if not _PG_URL:
        engine.dispose()


@pytest.fixture
def db():
    session = core_db.session_factory()()
    try:
        yield session
        session.commit()
    finally:
        session.close()


@pytest.fixture
def chat() -> bridge.FakeChatBridge:
    return bridge.get_chat_bridge()  # type: ignore[return-value]


@pytest.fixture
def social() -> bridge.FakeSocialBridge:
    return bridge.get_social_bridge()  # type: ignore[return-value]


@pytest.fixture
def fake_llm() -> llm.FakeLLM:
    return llm.get_llm()  # type: ignore[return-value]


@pytest.fixture
def make_user(db):
    counter = {"n": 0}

    def _make(name: str | None = None, **kwargs) -> User:
        counter["n"] += 1
        n = counter["n"]
        user = User(
            display_name=name or f"User {n}",
            email=kwargs.pop("email", f"user{n}@example.org"),
            zulip_user_id=kwargs.pop("zulip_user_id", f"z{n}"),
            mastodon_account_id=kwargs.pop("mastodon_account_id", f"ma{n}"),
            adult_confirmed=kwargs.pop("adult_confirmed", True),
            **kwargs,
        )
        db.add(user)
        db.commit()
        return user

    return _make


@pytest.fixture
def client():
    from agora.main import create_app

    with TestClient(create_app()) as c:
        yield c


def auth(user: User | str, roles: str = "") -> dict[str, str]:
    """Authorization header for a dev token: `client.get(url, headers=auth(user))`."""
    uid = user if isinstance(user, str) else user.id
    return {"Authorization": f"Bearer dev:{uid}:{roles}" if roles else f"Bearer dev:{uid}"}
