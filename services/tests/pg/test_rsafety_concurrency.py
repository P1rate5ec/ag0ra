"""Postgres races for the review-safety fixes: two staff members ban at the same moment (two-person rule, #3), and the
same signed Keycloak webhook call arrives twice at once (replay guard, #9). Real threads, separate sessions, a
barrier to start them together, setup committed first."""
from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import select

from agora.core import db as core_db
from agora.core.models import User
from agora.modules.account import webhook
from agora.modules.account.models import AccountWebhookReplay
from agora.modules.moderation import staff_actions
from agora.modules.moderation.models import Report

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


def _race(works: list) -> list:
    barrier, out, lock = threading.Barrier(len(works)), [], threading.Lock()

    def run(work) -> None:
        s = core_db.session_factory()()
        try:
            barrier.wait()
            res = work(s)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - collected and asserted on
            s.rollback()
            res = exc
        finally:
            s.close()
        with lock:
            out.append(res)

    threads = [threading.Thread(target=run, args=(w,)) for w in works]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_two_staff_banning_at_once_make_one_proposal_and_one_confirmation(db, make_user):
    mods = [make_user(f"Mod{i}") for i in range(2)]
    target = make_user("Target")
    db.commit()
    out = _race([lambda s, m=m: staff_actions.act(s, m.id, False, target.id, "ban", "spam") for m in mods])
    assert sorted(o["state"] for o in out) == ["applied", "proposed"], out  # without the lock: two proposals
    db.expire_all()
    assert db.get(User, target.id).status == "banned"
    rows = db.execute(select(Report).where(Report.target_user_id == target.id)).scalars().all()
    assert len(rows) == 1 and rows[0].status == "resolved"


def test_the_same_proposer_racing_itself_never_applies(db, make_user):
    mod, target = make_user("Mod"), make_user("Target")
    db.commit()
    out = _race([lambda s: staff_actions.act(s, mod.id, False, target.id, "ban", "x") for _ in range(4)])
    assert sum(1 for o in out if isinstance(o, dict) and o["state"] == "proposed") == 1
    db.expire_all()
    assert db.get(User, target.id).status == "active"


def test_a_signed_webhook_call_sent_twice_at_once_is_accepted_once(db):
    ts, sig = str(int(time.time())), "sha256=" + "ab" * 32
    out = _race([lambda s: webhook.remember(s, ts, sig) for _ in range(6)])
    assert sum(1 for o in out if o is None) == 1
    assert all(isinstance(o, webhook.WebhookAuthError) and o.status == 409 for o in out if o is not None)
    assert db.execute(select(AccountWebhookReplay)).scalars().all().__len__() == 1
