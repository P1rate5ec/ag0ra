"""Audit H1: each event handler runs in its own SAVEPOINT; a failing handler never breaks the publisher's commit
and never leaves half-applied rows behind."""
from collections.abc import Iterator

import pytest
from sqlalchemy import func, select

from agora.core import events, sideeffects
from agora.core.db import session_factory
from agora.core.models import Group, User
from agora.core.sideeffects import SideEffect

SEEN: list[str] = []


def _dup_user(db, payload):  # IntegrityError raised by flush (unique keycloak_sub)
    db.add(User(keycloak_sub="dup-sub", display_name="second"))
    db.flush()


def _half_then_boom(db, payload):  # flushes a row, then fails with a plain exception
    db.add(Group(name="half-applied", created_by="x"))
    db.flush()
    raise RuntimeError("boom after flush")


def _ok(db, payload):
    db.add(Group(name="ok-handler", created_by="x"))
    SEEN.append(payload["type"])


@sideeffects.handler("test.h1")
def _se(db, payload):
    SEEN.append("side-effect")


@pytest.fixture
def subscribed() -> Iterator[None]:
    for fn in (_dup_user, _half_then_boom, _ok):
        events.subscribe("t.h1")(fn)
    yield
    for fn in (_dup_user, _half_then_boom, _ok):
        events._handlers["t.h1"].remove(fn)


def test_failing_handlers_roll_back_only_their_own_work(subscribed):
    SEEN.clear()
    events.handler_failures.clear()
    s = session_factory()()
    s.add(User(keycloak_sub="dup-sub", display_name="first"))
    s.flush()
    sideeffects.enqueue(s, "test.h1", {})  # pending side effect queued before the failing handlers run
    events.publish(s, "t.h1", {"x_id": "1"})
    s.commit()  # must not raise PendingRollbackError
    s.close()

    check = session_factory()()
    assert check.scalar(select(func.count(User.id)).where(User.keycloak_sub == "dup-sub")) == 1
    names = set(check.scalars(select(Group.name)).all())
    assert "half-applied" not in names  # the plain exception's flushed row was rolled back
    assert "ok-handler" in names  # the healthy handler after the failures still committed
    assert SEEN == ["t.h1", "side-effect"]  # a failed savepoint did not drop the pending side effect
    assert check.scalar(select(SideEffect.status)) == "done"
    assert events.handler_failures["t.h1:_dup_user"] == 1
    assert events.handler_failures["t.h1:_half_then_boom"] == 1
    check.close()


def test_outer_rollback_still_discards_everything(subscribed):
    SEEN.clear()
    s = session_factory()()
    sideeffects.enqueue(s, "test.h1", {})
    events.publish(s, "t.h1", {})
    s.rollback()
    s.commit()
    assert "side-effect" not in SEEN
    assert s.scalar(select(func.count(Group.id))) == 0
    s.close()


def test_savepoint_before_any_write_does_not_autocommit():
    """The pysqlite recipe in make_engine: a savepoint opened first must not commit on RELEASE."""
    s = session_factory()()
    s.execute(select(1))
    with s.begin_nested():
        s.add(Group(name="inside-savepoint", created_by="x"))
    s.rollback()
    assert s.scalar(select(func.count(Group.id))) == 0
    s.close()
