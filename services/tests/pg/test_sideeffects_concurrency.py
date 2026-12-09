"""Postgres races (audit M2, M3): parallel connect requests, double accept, group joins at capacity.

Real threads, one session each, started together by a barrier. Run with
AGORA_TEST_DATABASE_URL=postgresql+psycopg://... (skipped on SQLite, which serializes writers anyway)."""
import os
import threading
from collections.abc import Callable

import pytest
from fastapi import HTTPException

from agora.core import db as core_db
from agora.core.models import GroupMember
from agora.modules.groups import service as groups_service
from agora.modules.requests import service as req_service
from agora.modules.requests.models import Connection, ConnectRequest, Interview

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


def run_parallel(fns: list[Callable]) -> list:
    barrier = threading.Barrier(len(fns))
    results: list = [None] * len(fns)

    def worker(i: int, fn: Callable) -> None:
        s = core_db.session_factory()()
        try:
            barrier.wait()
            out = fn(s)
            s.commit()
            results[i] = ("ok", out)
        except HTTPException as e:
            s.rollback()
            results[i] = ("http", e.status_code)
        except Exception as e:  # noqa: BLE001 - reported by the assertions
            s.rollback()
            results[i] = ("error", repr(e))
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i, f)) for i, f in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return results


def test_parallel_sends_respect_daily_cap(db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_REQUESTS_DAILY_CAP", "3")
    a = make_user("A")
    targets = [make_user(f"T{i}").id for i in range(8)]
    res = run_parallel([lambda s, t=t: req_service.create_request(s, a.id, t).id for t in targets])
    assert sorted(r[0] for r in res) == ["http"] * 5 + ["ok"] * 3, res
    assert all(r[1] == 429 for r in res if r[0] == "http")
    db.expire_all()
    assert db.query(ConnectRequest).filter_by(from_user_id=a.id).count() == 3


def test_parallel_sends_same_pair_make_one_pending_request(db, make_user):
    a, b = make_user("A"), make_user("B")
    fns = [lambda s: req_service.create_request(s, a.id, b.id).id] * 3 + [lambda s: req_service.create_request(s, b.id, a.id).id] * 3
    res = run_parallel(fns)
    assert [r[0] for r in res].count("ok") == 1, res
    assert all(r == ("http", 409) for r in res if r[0] != "ok"), res
    db.expire_all()
    assert db.query(ConnectRequest).filter_by(status="pending").count() == 1


def test_double_accept_opens_one_dm_and_never_500s(db, make_user, chat):
    a, b = make_user("A"), make_user("B")
    rid = req_service.create_request(db, a.id, b.id).id
    db.commit()
    res = run_parallel([lambda s: req_service.accept(s, rid, b.id)[1].id] * 4)
    assert all(r[0] == "ok" for r in res), res
    assert len({r[1] for r in res}) == 1  # every caller gets the same interview
    db.expire_all()
    assert db.query(Interview).count() == 1 and db.query(Connection).count() == 1
    assert len(chat.called("open_dm")) == 1
    assert db.query(Interview).one().conversation_id


def test_group_joins_at_capacity(db, make_user):
    owner = make_user("Owner")
    joiners = [make_user(f"J{i}") for i in range(6)]
    for j in joiners:
        x, y = sorted((owner.id, j.id))
        db.add(Connection(user_a=x, user_b=y))
    db.commit()
    g = groups_service.create_group(db, owner.id, "Small", cap=3)
    db.commit()
    invite_ids = [groups_service.invite(db, g, owner.id, j.id).id for j in joiners]
    db.commit()
    res = run_parallel([lambda s, i=i, u=j.id: groups_service.accept_invite(s, i, u).id
                        for i, j in zip(invite_ids, joiners)])
    assert [r[0] for r in res].count("ok") == 2, res
    assert all(r == ("http", 409) for r in res if r[0] != "ok"), res
    db.expire_all()
    assert db.query(GroupMember).filter_by(group_id=g.id, left_at=None).count() == 3
