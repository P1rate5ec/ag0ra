"""Core lane concurrency proofs on Postgres (audit M1, H5, H1). Real threads, separate sessions, one barrier."""
from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import func, select

from agora.core import groups, llm
from agora.core.db import session_factory
from agora.core.models import Group, GroupMember, User

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
N = 8


def _run(n: int, fn) -> list:
    barrier = threading.Barrier(n)
    out: list = [None] * n

    def worker(i: int) -> None:
        s = session_factory()()
        try:
            barrier.wait()
            out[i] = fn(s, i)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - recorded and asserted on
            s.rollback()
            out[i] = exc
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


def test_concurrent_joins_leave_exactly_one_active_membership(chat, monkeypatch):
    real = groups.membership

    def slow_membership(db, group_id, user_id):  # widen the check-then-insert window so every thread sees "absent"
        found = real(db, group_id, user_id)
        if found is None:
            time.sleep(0.3)
        return found

    monkeypatch.setattr(groups, "membership", slow_membership)
    s = session_factory()()
    owner, joiner = User(display_name="o", zulip_user_id="zo"), User(display_name="j", zulip_user_id="zj")
    s.add_all([owner, joiner])
    s.flush()
    g = groups.create_group(s, "race", owner.id)
    s.commit()
    gid, uid = g.id, joiner.id
    s.close()

    out = _run(N, lambda db, i: groups.add_member(db, gid, uid).id)
    errors = [o for o in out if isinstance(o, Exception)]
    assert errors == []
    with session_factory()() as check:
        rows = check.scalars(select(GroupMember).where(GroupMember.group_id == gid, GroupMember.user_id == uid,
                                                       GroupMember.left_at.is_(None))).all()
    assert len(rows) == 1 and set(out) == {rows[0].id}


def test_concurrent_ai_calls_cannot_overrun_the_budget():
    from agora.modules.agents import gateway
    from agora.modules.agents import runtime as rt

    class Slow(llm.FakeLLM):
        def complete(self, system, messages, max_tokens=1024, tier="standard"):
            time.sleep(0.3)  # every call is in flight at once: a read-then-check budget would let all through
            return llm.LLMResult(text="ok", input_tokens=10, output_tokens=max_tokens)

    llm.set_llm(Slow())
    s = session_factory()()
    rt.set_budget(s, "owner", "u-budget", daily_tokens=3 * 1100, daily_usd=1000.0, monthly_usd=1000.0)
    s.commit()
    s.close()
    msg = [{"role": "user", "content": "x" * 40}]
    out = _run(N, lambda db, i: gateway.complete(db, purpose="race", system="S", messages=msg, owner_id="u-budget",
                                                 max_tokens=1000))
    ok = [o for o in out if o == "ok"]
    refused = [o for o in out if isinstance(o, rt.BudgetExceeded)]
    assert len(ok) == 3 and len(refused) == N - 3, out
    with session_factory()() as check:
        assert rt.usage_totals(check, "owner", "u-budget")["day"]["tokens"] <= 3 * 1100


def test_usage_survives_the_callers_rollback():
    from agora.modules.agents import gateway
    from agora.modules.agents.models import Usage

    with session_factory()() as s:
        s.add(Group(name="rolled back", created_by="x"))
        gateway.complete(s, purpose="survive", system="S", messages=[{"role": "user", "content": "hi"}], owner_id="u-r")
        s.rollback()
    with session_factory()() as check:
        assert check.scalar(select(func.count(Usage.id)).where(Usage.purpose == "survive")) == 1
        assert check.scalar(select(func.count(Group.id)).where(Group.name == "rolled back")) == 0


def test_failing_handler_does_not_poison_the_publisher_on_postgres():
    from agora.core import events

    def dup(db, payload):
        db.add(User(keycloak_sub="pg-dup", display_name="2"))
        db.flush()

    events.subscribe("t.pg")(dup)
    try:
        with session_factory()() as s:
            s.add(User(keycloak_sub="pg-dup", display_name="1"))
            s.flush()
            events.publish(s, "t.pg", {})
            s.add(Group(name="after handler", created_by="x"))
            s.commit()
    finally:
        events._handlers["t.pg"].remove(dup)
    with session_factory()() as check:
        assert check.scalar(select(func.count(Group.id)).where(Group.name == "after handler")) == 1


def test_parallel_enqueue_same_key_makes_one_pending_row(db):
    """Review finding 10: both transactions pass the dedupe SELECT before either inserts (a barrier after the
    SELECT forces the race); the partial unique index keeps exactly one pending row and neither caller fails."""
    import threading

    from sqlalchemy import func, select

    from agora.core import db as core_db
    from agora.core import sideeffects
    from agora.core.sideeffects import SideEffect

    key = "race:" + sideeffects.new_id()
    barrier = threading.Barrier(2)
    results: list = [None, None]
    errors: list = []

    def run(i: int) -> None:
        s = core_db.session_factory()()
        real = s.scalar

        def scalar_then_wait(*a, **k):
            out = real(*a, **k)
            barrier.wait(10)
            return out

        s.scalar = scalar_then_wait  # type: ignore[method-assign]
        try:
            results[i] = sideeffects.enqueue(s, "test.noop", {"i": i}, key=key)
            s.info.pop("agora_sideeffects_pending", None)  # no after-commit run: no handler for this kind
            s.commit()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            s.rollback()
        finally:
            s.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    assert sorted(r is None for r in results) == [False, True]
    s = core_db.session_factory()()
    try:
        n = s.scalar(select(func.count()).select_from(SideEffect).where(SideEffect.key == key,
                                                                         SideEffect.status == "pending"))
        assert n == 1
        s.query(SideEffect).filter(SideEffect.key == key).delete()
        s.commit()
    finally:
        s.close()
