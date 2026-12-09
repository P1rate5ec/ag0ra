"""Alembic migrations must build exactly the schema the models describe.

Runs on a throwaway SQLite file by default. Set AGORA_TEST_MIGRATIONS_URL to an EMPTY Postgres (with pgvector)
database to run the same checks there (not the suite database: conftest creates tables in that one); both tests use
it, and each leaves the database at head. scripts/ci_local.sh (job `migrations`) runs the same sequence on Postgres.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[2]


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "AGORA_DATABASE_URL": url}
    return subprocess.run([sys.executable, "-m", "alembic", *args], check=False, cwd=SERVICES,
                          env=env, capture_output=True, text=True, timeout=600)


def test_migrations_match_models(tmp_path):
    url = os.environ.get("AGORA_TEST_MIGRATIONS_URL") or f"sqlite+pysqlite:///{tmp_path / 'migrations.db'}"
    up = _alembic(url, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]
    check = _alembic(url, "check")
    assert check.returncode == 0, (check.stdout + check.stderr)[-2000:]
    assert "No new upgrade operations detected" in check.stdout + check.stderr


PARTIAL_DOWN = "7e2c9a4b1d60"  # the account/safety merge: downgrading past it exercises every later migration


def test_every_migration_downgrades_and_reapplies(tmp_path):
    # "downgrade -1" is ambiguous at a merge revision, so walk all the way down to base and back up, then down to a
    # mid-history merge and up again, and check the schema still matches the models.
    url = os.environ.get("AGORA_TEST_MIGRATIONS_URL") or f"sqlite+pysqlite:///{tmp_path / 'roundtrip.db'}"
    for step in (("upgrade", "head"), ("downgrade", "base"), ("upgrade", "head"),
                 ("downgrade", PARTIAL_DOWN), ("upgrade", "head"), ("check",)):
        res = _alembic(url, *step)
        assert res.returncode == 0, (step, (res.stdout + res.stderr)[-2000:])
