"""Alembic env: metadata = every module's tables (loaded the same way the app loads them)."""
from __future__ import annotations

from alembic import context

from agora.core import models as _core  # noqa: F401
from agora.core.config import get_settings
from agora.core.db import Base, make_engine
from agora.main import load_modules

load_modules()
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=get_settings().database_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(get_settings().database_url)  # also probes/creates pgvector
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
