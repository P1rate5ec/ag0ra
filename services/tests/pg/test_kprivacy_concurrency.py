"""kprivacy lane concurrency proofs on Postgres (Kimi M1 remainder): concurrent leave/demote/remove between two
admins can never leave a group with members and no admin. Real threads, separate sessions, one barrier."""
from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import select

from agora.core import groups as core
from agora.core.db import session_factory
from agora.core.models import GroupMember, User
from agora.modules.groups import service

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


@pytest.fixture
def slow_admin_check(monkeypatch):
    """Widen the check-then-act window: every thread reads "two admins" and then waits before acting."""
    real = service._admin_ids

    def slow(db, group_id):
        ids = real(db, group_id)
        time.sleep(0.3)
        return ids

    monkeypatch.setattr(service, "_admin_ids", slow)


def _two_admin_group(chat) -> tuple[str, str, str, str]:
    s = session_factory()()
    a, b, m = (User(display_name=n, zulip_user_id=f"z{n}") for n in ("a", "b", "m"))
    s.add_all([a, b, m])
    s.flush()
    g = core.create_group(s, "race", a.id, [b.id, m.id])
    core.membership(s, g.id, b.id).role = "admin"
    s.commit()
    ids = (g.id, a.id, b.id, m.id)
    s.close()
    return ids


def _admins(gid: str) -> list[str]:
    with session_factory()() as s:
        return list(s.scalars(select(GroupMember.user_id).where(
            GroupMember.group_id == gid, GroupMember.role == "admin", GroupMember.left_at.is_(None))))


def test_two_admins_leaving_at_once_keep_one_admin(chat, slow_admin_check):
    gid, a, b, _ = _two_admin_group(chat)
    out = _run([lambda db: service.leave(db, core.get_group(db, gid), a),
                lambda db: service.leave(db, core.get_group(db, gid), b)])
    assert sum(isinstance(o, Exception) for o in out) == 1
    assert len(_admins(gid)) == 1


def test_two_admins_demoting_each_other_keep_one_admin(chat, slow_admin_check):
    gid, a, b, _ = _two_admin_group(chat)
    out = _run([lambda db: service.change_role(db, core.get_group(db, gid), b, "member", actor_id=a),
                lambda db: service.change_role(db, core.get_group(db, gid), a, "member", actor_id=b)])
    assert sum(isinstance(o, Exception) for o in out) == 1
    assert len(_admins(gid)) == 1


def test_two_admins_removing_each_other_keep_one_admin(chat):
    gid, a, b, _ = _two_admin_group(chat)
    # Both routes already passed their admin check; the service re-checks under the group lock.
    out = _run([lambda db: service.remove(db, core.get_group(db, gid), a, b),
                lambda db: service.remove(db, core.get_group(db, gid), b, a)])
    assert sum(isinstance(o, Exception) for o in out) == 1
    assert len(_admins(gid)) == 1


def test_leave_and_demote_race_keeps_one_admin(chat, slow_admin_check):
    gid, a, b, _ = _two_admin_group(chat)
    out = _run([lambda db: service.leave(db, core.get_group(db, gid), a),
                lambda db: service.change_role(db, core.get_group(db, gid), b, "member", actor_id=b)])
    assert sum(isinstance(o, Exception) for o in out) == 1
    assert len(_admins(gid)) == 1
