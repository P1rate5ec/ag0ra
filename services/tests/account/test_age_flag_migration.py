"""Third-pass N5 (a): migration c4e8a1f2b9d3 clears age flags that cannot be proven to come from the birth-date check.
Before it, an account that used the old bare /confirm-adult claim stayed adult forever (a9e13c0b7f21 copied the
claim into age_checked, and the check is write-once)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.core.test_migrations import _alembic

COLS = ("id, display_name, status, is_admin, is_agent, adult_confirmed, age_checked, created_at, updated_at")


def _user(conn: sa.Connection, uid: str, adult: bool, checked: bool, agent: bool = False) -> None:
    conn.execute(sa.text(f"INSERT INTO users ({COLS}) VALUES (:id, :id, 'active', 0, :ag, :a, :c, "
                         "'2026-12-01', '2026-12-01')"), {"id": uid, "a": adult, "c": checked, "ag": agent})


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Path:
    """A database migrated to e1f2a3b4c5d6 once per module (the upgrade takes ~25 s); each test gets a copy."""
    path = tmp_path_factory.mktemp("agemig") / "template.db"
    up = _alembic(f"sqlite+pysqlite:///{path}", "upgrade", "e1f2a3b4c5d6")
    assert up.returncode == 0, up.stderr[-2000:]
    return path


def _setup(template: Path, tmp_path: Path, name: str) -> tuple[str, sa.Engine]:
    shutil.copy(template, tmp_path / name)
    url = f"sqlite+pysqlite:///{tmp_path / name}"
    return url, sa.create_engine(url)


def test_unproven_age_flags_are_cleared(template, tmp_path):
    url, eng = _setup(template, tmp_path, "m.db")
    with eng.begin() as conn:
        _user(conn, "bare", adult=True, checked=True)  # old bare claim, copied by a9e13c0b7f21
        _user(conn, "proven", adult=True, checked=True)  # did the birth-date check: event on record
        _user(conn, "teen", adult=False, checked=True)  # did the check as a teen: event on record
        _user(conn, "never", adult=False, checked=False)
        _user(conn, "agent", adult=True, checked=True, agent=True)
        for uid in ("proven", "teen"):
            conn.execute(sa.text("INSERT INTO event_log (id, type, payload, created_at) VALUES (:i, 'user.age_checked', "
                                 ":p, '2026-12-05')"), {"i": "e-" + uid, "p": json.dumps({"user_id": uid})})
    up = _alembic(url, "upgrade", "c4e8a1f2b9d3")
    assert up.returncode == 0, up.stderr[-2000:]
    with eng.connect() as conn:
        rows = {r.id: (bool(r.adult_confirmed), bool(r.age_checked))
                for r in conn.execute(sa.text("SELECT id, adult_confirmed, age_checked FROM users"))}
    eng.dispose()
    assert rows == {"bare": (False, False), "proven": (True, True), "teen": (False, True),
                    "never": (False, False), "agent": (True, True)}


def _flags(eng: sa.Engine) -> dict[str, tuple[bool, bool]]:
    with eng.connect() as conn:
        return {r.id: (bool(r.adult_confirmed), bool(r.age_checked))
                for r in conn.execute(sa.text("SELECT id, adult_confirmed, age_checked FROM users"))}


def test_teen_whose_event_expired_keeps_the_check(template, tmp_path):
    """Review finding 6: the bare claim only ever set the adult flag, so a teen account (checked, not adult) came from
    the real check even when its event has expired from event_log. Before: cleared, and could re-answer as adult."""
    url, eng = _setup(template, tmp_path, "teen.db")
    with eng.begin() as conn:
        _user(conn, "old-teen", adult=False, checked=True)  # checked > 7 days ago: event purged
        _user(conn, "bare", adult=True, checked=True)
    up = _alembic(url, "upgrade", "c4e8a1f2b9d3")
    assert up.returncode == 0, up.stderr[-2000:]
    assert _flags(eng) == {"old-teen": (False, True), "bare": (False, False)}
    eng.dispose()


def test_mass_reset_is_refused_without_an_explicit_choice(template, tmp_path, monkeypatch):
    """Review finding 6: on a real database older than the event retention, every adult would lack a proof event.
    The migration refuses to clear more than AGORA_AGE_RESET_MAX accounts unless told to apply or skip."""
    url, eng = _setup(template, tmp_path, "mass.db")
    with eng.begin() as conn:
        for i in range(5):
            _user(conn, f"adult{i}", adult=True, checked=True)
    monkeypatch.setenv("AGORA_AGE_RESET_MAX", "3")
    monkeypatch.delenv("AGORA_AGE_RESET", raising=False)
    up = _alembic(url, "upgrade", "c4e8a1f2b9d3")
    assert up.returncode != 0 and "AGORA_AGE_RESET" in up.stderr
    assert all(v == (True, True) for v in _flags(eng).values())  # nothing cleared, migration not applied
    monkeypatch.setenv("AGORA_AGE_RESET", "skip")
    up = _alembic(url, "upgrade", "c4e8a1f2b9d3")
    assert up.returncode == 0, up.stderr[-2000:]
    assert all(v == (True, True) for v in _flags(eng).values())
    eng.dispose()


def test_mass_reset_applies_when_explicitly_asked(template, tmp_path, monkeypatch):
    url, eng = _setup(template, tmp_path, "apply.db")
    with eng.begin() as conn:
        for i in range(5):
            _user(conn, f"adult{i}", adult=True, checked=True)
    monkeypatch.setenv("AGORA_AGE_RESET_MAX", "3")
    monkeypatch.setenv("AGORA_AGE_RESET", "apply")
    up = _alembic(url, "upgrade", "c4e8a1f2b9d3")
    assert up.returncode == 0, up.stderr[-2000:]
    assert all(v == (False, False) for v in _flags(eng).values())
    eng.dispose()


def test_age_checked_events_are_never_purged(db):
    from datetime import timedelta

    from agora.core import events
    from agora.core.ids import utcnow
    from agora.core.models import EventLog

    eid = events.publish(db, "user.age_checked", {"user_id": "u1", "adult": True})
    db.flush()
    db.get(EventLog, eid).created_at = utcnow() - timedelta(days=400)
    db.flush()
    events.purge_expired(db)
    db.expire_all()
    row = db.get(EventLog, eid)
    assert row is not None and row.payload.get("user_id") == "u1"
