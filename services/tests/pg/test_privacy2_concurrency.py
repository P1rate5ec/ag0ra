"""privacy2 lane concurrency proof on Postgres (third-pass N9): two admins switching a group to AI at the same moment
both succeed, leave exactly one AI window row, and the window start is set once. Real threads, separate sessions."""
from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import func, select

from agora.core import groups as core
from agora.core.db import session_factory
from agora.core.models import User
from agora.modules.agents import consent
from agora.modules.agents.models import GroupAiWindow

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


def _run(fns: list) -> list:
    barrier = threading.Barrier(len(fns))
    out: list = [None] * len(fns)

    def worker(i: int) -> None:
        s = session_factory()()
        try:
            barrier.wait()
            out[i] = fns[i](s)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - recorded and asserted on
            s.rollback()
            out[i] = exc
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(fns))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


def test_concurrent_first_ai_switch_leaves_one_window(chat, monkeypatch):
    s = session_factory()()
    owner = User(display_name="o", zulip_user_id="zo-p2", status="active")
    s.add(owner)
    s.flush()
    g = core.create_group(s, "race", owner.id)
    s.commit()
    gid = g.id
    s.close()
    real = consent.window

    def slow(db, group_id):  # widen the "no row yet" window so both threads try to insert
        row = real(db, group_id)
        time.sleep(0.3)
        return row

    monkeypatch.setattr(consent, "window", slow)
    out = _run([lambda db: consent.record_policy_change(db, gid, "read"),
                lambda db: consent.record_policy_change(db, gid, "read")])
    assert not any(isinstance(o, Exception) for o in out), out
    s = session_factory()()
    try:
        assert s.scalar(select(func.count(GroupAiWindow.id)).where(GroupAiWindow.group_id == gid)) == 1
        row = s.execute(select(GroupAiWindow).where(GroupAiWindow.group_id == gid)).scalar_one()
        assert row.policy == "read" and row.ai_since is not None
    finally:
        s.close()
