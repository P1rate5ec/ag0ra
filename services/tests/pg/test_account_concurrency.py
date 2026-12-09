"""Postgres races for the account lane (audit C1 write-once age check, audit H4 single erasure start)."""
from __future__ import annotations

import os
import threading
from datetime import date

import pytest
from sqlalchemy import func, select

from agora.core import db as core_db
from agora.core.models import User
from agora.modules.account import agegate, erasure
from agora.modules.account.models import AccountErasure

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


def test_concurrent_age_checks_write_once(db):
    u = User(display_name="Racer", adult_confirmed=False, status="pending")
    db.add(u)
    db.commit()
    today = date.today()

    def check(s, i):
        user = s.get(User, u.id)
        years = 15 if i % 2 else 30  # half claim teen, half claim adult, all at once
        try:
            return agegate.confirm_age(s, user, date(today.year - years, 1, 1))
        except agegate.AgeCheckError as exc:
            return exc.status

    out = _race(check)
    db.expire_all()
    final = db.get(User, u.id)
    winners = [r for r in out if isinstance(r, dict)]
    assert final.age_checked
    assert all(r["adult_confirmed"] == final.adult_confirmed for r in winners)  # nobody saw another outcome
    assert sorted({r for r in out if not isinstance(r, dict)}) in ([], [409])
    assert len(winners) + out.count(409) == N


def test_concurrent_deletions_start_one_erasure(db):
    u = User(display_name="Leaver", email="leaver@example.org", adult_confirmed=True)
    db.add(u)
    db.commit()
    out = _race(lambda s, i: erasure.start(s, u.id) is not None)
    assert out.count(True) == 1 and out.count(False) == N - 1, out
    n = db.scalar(select(func.count()).select_from(AccountErasure).where(AccountErasure.user_id == u.id))
    assert n == 1
