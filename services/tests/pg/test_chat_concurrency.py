"""Parallel requests marking the same conversation read at once (e.g. two tabs) leave exactly one marker row, at the highest id."""
from __future__ import annotations

import os
import threading

import pytest
from sqlalchemy import func, select

from agora.core.db import session_factory
from agora.core.models import User
from agora.modules.chat import service
from agora.modules.chat.models import ReadMarker

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


def test_parallel_mark_read_creates_one_marker():
    s = session_factory()()
    u = User(display_name="Ann", email="ann@example.org", zulip_user_id="z1", age_checked=True)
    s.add(u)
    s.commit()
    uid = u.id
    s.close()
    n = 8
    barrier = threading.Barrier(n)
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        db = session_factory()()
        try:
            barrier.wait()
            service.set_marker(db, uid, "42", str(100 + i))
            db.commit()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    db = session_factory()()
    assert db.scalar(select(func.count()).select_from(ReadMarker).where(ReadMarker.user_id == uid)) == 1
    assert db.scalar(select(ReadMarker.message_id).where(ReadMarker.user_id == uid)) == str(100 + n - 1)
    db.close()
