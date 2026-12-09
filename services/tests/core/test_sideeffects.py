from sqlalchemy import select

from agora.core import sideeffects
from agora.core.db import session_factory
from agora.core.sideeffects import SideEffect

CALLS: list[dict] = []


@sideeffects.handler("test.ok")
def _ok(db, payload):
    CALLS.append(payload)


@sideeffects.handler("test.boom")
def _boom(db, payload):
    raise RuntimeError("engine down")


def test_runs_after_commit_not_before():
    CALLS.clear()
    s = session_factory()()
    sideeffects.enqueue(s, "test.ok", {"n": 1})
    s.flush()
    assert CALLS == []
    s.commit()
    assert CALLS == [{"n": 1}]
    assert s.scalar(select(SideEffect.status)) == "done"
    s.close()


def test_rollback_calls_nothing():
    CALLS.clear()
    s = session_factory()()
    sideeffects.enqueue(s, "test.ok", {"n": 2})
    s.rollback()
    s.commit()
    assert CALLS == []
    assert s.scalar(select(SideEffect)) is None
    s.close()


def test_failure_is_retried_then_dead(db):
    sideeffects.enqueue(db, "test.boom", {})
    for _ in range(sideeffects.MAX_ATTEMPTS):
        sideeffects.drain(db)
    row = db.scalar(select(SideEffect))
    assert row.status == "dead" and row.attempts == sideeffects.MAX_ATTEMPTS
    assert row.last_error == "RuntimeError"
    assert sideeffects.dead_letters(db)[0]["kind"] == "test.boom"


def test_key_dedupes_pending(db):
    assert sideeffects.enqueue(db, "test.ok", {}, key="k1")
    db.flush()
    assert sideeffects.enqueue(db, "test.ok", {}, key="k1") is None
