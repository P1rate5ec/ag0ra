"""Database layer: SQLAlchemy 2 (sync). Postgres + pgvector in production, SQLite in tests and local dev."""
from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import DateTime, Float, String, create_engine, select
from sqlalchemy import event as sa_event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import JSON, Text, TypeDecorator

from .config import get_settings
from .ids import new_id, utcnow


class Base(DeclarativeBase):
    pass


class IdMixin:
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class JSONType(TypeDecorator):
    """JSON column that works on both Postgres (JSONB) and SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import JSONB

            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())


# Set by `make_engine` for Postgres: True when the pgvector extension exists (or could be created). Without it,
# embeddings fall back to JSON text and `nearest` scans in Python (correct, slow on big tables).
PGVECTOR: bool = False


def _probe_pgvector(engine: Engine) -> bool:
    import os

    if os.environ.get("AGORA_PGVECTOR", "auto") == "0":
        return False
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        return True
    except Exception:  # noqa: BLE001 - extension not installed or no privilege
        import logging

        logging.getLogger("agora.db").warning("pgvector unavailable: embeddings stored as JSON text (slow nearest)")
        return False


class EmbeddingType(TypeDecorator):
    """Vector column: pgvector `vector(dim)` on Postgres with the extension, JSON text elsewhere."""

    impl = Text
    cache_ok = True

    def __init__(self, dim: int = 256):
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql" and PGVECTOR:
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector(self.dim))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        vec = [float(x) for x in value]
        if dialect.name == "postgresql" and PGVECTOR:
            return vec
        return json.dumps(vec)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            return json.loads(value)
        return [float(x) for x in value]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if na == 0 or nb == 0:
        return 0.0
    return float(va @ vb / (na * nb))


def nearest(
    db: Session,
    model: Any,
    column: Any,
    query_vec: Sequence[float],
    k: int = 20,
    where: Sequence[Any] = (),
) -> list[tuple[Any, float]]:
    """Top-k rows of `model` by cosine similarity of `column` to `query_vec`.

    Returns (row, similarity) pairs, best first. Uses pgvector's `<=>` on Postgres and an
    in-Python scan elsewhere (fine for tests and small local data).
    """
    stmt = select(model).where(column.is_not(None), *where)
    if db.get_bind().dialect.name == "postgresql" and PGVECTOR:
        # return_type: without it the distance inherits the vector column's type and is parsed as a vector.
        dist = column.op("<=>", return_type=Float())(list(map(float, query_vec)))
        rows = db.execute(stmt.add_columns(dist.label("dist")).order_by(dist).limit(k)).all()
        return [(row[0], 1.0 - float(row[1])) for row in rows]
    rows = db.execute(stmt).scalars().all()
    scored = [(row, cosine(getattr(row, column.key), query_vec)) for row in rows]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:k]


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def pool_options() -> dict[str, Any]:
    """Explicit pool sizing (audit H5). One uvicorn process serves every request from one pool, so size it for the
    expected concurrency: AGORA_DB_POOL_SIZE (default 10), AGORA_DB_MAX_OVERFLOW (default 20),
    AGORA_DB_POOL_TIMEOUT seconds to wait for a free connection before failing (default 10, so an exhausted pool
    answers with an error instead of hanging), AGORA_DB_POOL_RECYCLE seconds (default 1800)."""
    return {"pool_size": max(1, _env_int("AGORA_DB_POOL_SIZE", 10)),
            "max_overflow": max(0, _env_int("AGORA_DB_MAX_OVERFLOW", 20)),
            "pool_timeout": max(1, _env_int("AGORA_DB_POOL_TIMEOUT", 10)),
            "pool_recycle": max(60, _env_int("AGORA_DB_POOL_RECYCLE", 1800))}


_SQLITE_TXN_STARTERS = ("insert", "update", "delete", "replace", "savepoint")


def _sqlite_savepoints(engine: Engine) -> None:
    """Variant of SQLAlchemy's pysqlite savepoint recipe. The stdlib driver's own transaction handling breaks
    SAVEPOINT: a savepoint opened before any write starts a transaction the driver does not know about, and its
    RELEASE commits it. So the driver's handling is switched off and BEGIN is emitted here, before the first write
    OR savepoint of a transaction (the driver's own rule plus savepoints). Plain reads still run outside a
    transaction, as before: emitting BEGIN on the first SELECT (the full recipe) makes every reader hold a lock
    until it commits, and concurrent sessions on a file database then fail with "database is locked". With
    StaticPool (tests) sessions share one connection, so BEGIN is skipped when it is already in a transaction."""

    @sa_event.listens_for(engine, "connect")
    def _connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None

    @sa_event.listens_for(engine, "before_cursor_execute")
    def _begin_before_write(conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        dbapi = conn.connection.dbapi_connection
        if not dbapi.in_transaction and statement.lstrip()[:9].lower().startswith(_SQLITE_TXN_STARTERS):
            dbapi.execute("BEGIN")


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url or url.endswith("://"):
            kwargs["poolclass"] = StaticPool
        sqlite_engine = create_engine(url, **kwargs)
        _sqlite_savepoints(sqlite_engine)
        return sqlite_engine
    global PGVECTOR
    engine = create_engine(url, pool_pre_ping=True, **pool_options())
    if engine.dialect.name == "postgresql":
        PGVECTOR = _probe_pgvector(engine)
    return engine


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def set_engine(engine: Engine) -> None:
    """Swap the engine (tests)."""
    global _engine, _SessionLocal
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def get_db() -> Iterator[Session]:
    """FastAPI dependency. Commits on success, rolls back on error."""
    db = session_factory()()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_all_enabled() -> bool:
    """create_all runs only for tests (AGORA_ENV=test) or when AGORA_DB_CREATE_ALL=1 is set explicitly (local dev).
    Everywhere else the schema comes from Alembic (`alembic upgrade head`, the compose `migrate` service), so a
    model change without a migration fails loudly instead of being papered over (audit M6; CI runs `alembic check`
    in tests/core/test_migrations.py)."""
    flag = os.environ.get("AGORA_DB_CREATE_ALL", "").strip().lower()
    if flag in ("0", "false", "no"):
        return False
    return flag in ("1", "true", "yes") or get_settings().env == "test"


def init_db() -> bool:
    """Create missing tables when `create_all_enabled()`; returns whether it ran. Always opens the engine (so the
    pgvector probe runs at startup)."""
    engine = get_engine()  # make_engine already probed/created the pgvector extension on Postgres
    if not create_all_enabled():
        return False
    Base.metadata.create_all(engine)
    return True
