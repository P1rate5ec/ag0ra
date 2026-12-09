"""Postgres race for the safety lane: a two-person ban cannot be completed by one moderator double-submitting
(third-pass audit N11)."""
from __future__ import annotations

import os
import threading

import pytest
from sqlalchemy import select

from agora.core import db as core_db
from agora.core.models import User
from agora.modules.moderation import service
from agora.modules.moderation.models import AuditLog, Report

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
N = 6


def _race(work) -> list:
    barrier, out, lock = threading.Barrier(N), [], threading.Lock()

    def run(i: int) -> None:
        s = core_db.session_factory()()
        try:
            barrier.wait()
            res = work(s, i)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - collected and asserted on
            s.rollback()
            res = exc
        finally:
            s.close()
        with lock:
            out.append(res)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(N)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_one_moderator_double_submitting_a_ban_only_proposes(db):
    rep, bad, mod = User(display_name="R"), User(display_name="B"), User(display_name="M")
    db.add_all([rep, bad, mod])
    db.commit()
    rid = service.create_report(db, rep.id, "user", bad.id, "spam").id
    db.commit()
    out = _race(lambda s, i: service.resolve(s, rid, mod.id, "ban").status)
    db.expire_all()
    assert db.get(User, bad.id).status == "active"
    assert db.get(Report, rid).status == "awaiting_second" and db.get(Report, rid).proposed_by == mod.id
    assert out.count("awaiting_second") == 1  # the others were refused ("a second moderator ... must confirm")
    proposals = db.execute(select(AuditLog).where(AuditLog.action == "report.propose.ban",
                                                  AuditLog.subject_id == rid)).scalars().all()
    assert len(proposals) == 1
