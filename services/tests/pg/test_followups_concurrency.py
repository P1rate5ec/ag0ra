"""Postgres race for bot DMs: many parallel "open DM" requests from one member store one conversation."""
from __future__ import annotations

import os
import threading

import pytest
from sqlalchemy import func, select

from agora.core import db as core_db
from agora.modules.bots import dm, service
from agora.modules.bots.models import BotDm

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
N = 6


def test_concurrent_bot_dm_open_stores_one_row(db, make_user, chat):
    owner, member = make_user("Owner"), make_user("Member")
    bot, _secret = service.register_bot(db, owner.id, "Racer Bot", "https://bots.example.org/hook", is_public=True)
    db.commit()
    barrier, out, lock = threading.Barrier(N), [], threading.Lock()

    def run() -> None:
        s = core_db.session_factory()()
        try:
            barrier.wait()
            res = dm.open_bot_dm(s, member.id, bot.id)["conversation_id"]
            s.commit()
        except Exception as exc:  # noqa: BLE001 - collected and asserted on
            s.rollback()
            res = exc
        finally:
            s.close()
        with lock:
            out.append(res)

    threads = [threading.Thread(target=run) for _ in range(N)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not [r for r in out if isinstance(r, Exception)], out
    db.expire_all()
    rows = db.execute(select(BotDm).where(BotDm.bot_id == bot.id, BotDm.user_id == member.id)).scalars().all()
    assert len(rows) == 1
    assert set(out) == {rows[0].conversation_id}
    assert db.execute(select(func.count()).select_from(BotDm)).scalar() == 1
