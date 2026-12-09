"""Postgres races for the identity lane: concurrent first requests of a brand-new member (account_provisioning unique
violation, reported from another thread) and the AI gateway holding a pooled connection for the whole model call
(third-pass audit N22). Real threads, separate sessions, a barrier to start them together."""
from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from agora.core import auth as core_auth
from agora.core import db as core_db
from agora.core import llm
from agora.core.models import User
from agora.modules.account import service as account
from agora.modules.account.models import AccountProvisioning
from agora.modules.agents import gateway

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
N = 6


def _race(work, n: int = N) -> list:
    barrier, out, lock = threading.Barrier(n), [], threading.Lock()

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

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_concurrent_first_requests_of_a_new_member(db, monkeypatch):
    """N parallel first requests with the same new token: each authenticates (creating the User once) and reads the
    provisioning row like GET /account/me. Before the fix one of them failed with UNIQUE account_provisioning.user_id."""
    monkeypatch.setattr(core_auth, "decode_token", lambda _t: {"sub": "kc-race", "email": "r@x.org", "name": "Racer"})

    def first_request(s: Session, i: int) -> str:
        # GET /account/me, a route open before the age check (without a request the gate fails closed: review #7)
        req = Request({"type": "http", "method": "GET", "path": "/v1/account/me", "headers": [], "query_string": b"",
                       "client": ("127.0.0.1", 1), "state": {"agora_user_rate_checked": True}})
        p = core_auth._principal("Bearer real.jwt.token", s, allow_banned=False, request=req)
        account.get_provisioning(s, p.user_id)
        return p.user_id

    out = _race(first_request)
    assert all(isinstance(x, str) for x in out), [x for x in out if not isinstance(x, str)]
    assert len(set(out)) == 1
    assert db.scalar(select(func.count(User.id)).where(User.keycloak_sub == "kc-race")) == 1
    assert db.scalar(select(func.count(AccountProvisioning.id)).where(AccountProvisioning.user_id == out[0])) == 1


def test_provisioning_insert_race_is_deterministic_safe(db):
    """Session A inserts the row and holds its transaction; B's insert blocks on the unique index; A commits; B must
    read A's row instead of raising IntegrityError (the reported 500)."""
    u = User(display_name="New", status="pending")
    db.add(u)
    db.commit()
    a = core_db.session_factory()()
    row_a = account.get_provisioning(a, u.id)
    result: dict = {}

    def b_side() -> None:
        b = core_db.session_factory()()
        try:
            result["row"] = account.get_provisioning(b, u.id).id
            b.commit()
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc
            b.rollback()
        finally:
            b.close()

    t = threading.Thread(target=b_side)
    t.start()
    time.sleep(0.5)  # B is now waiting on A's uncommitted unique key
    a.commit()
    a.close()
    t.join(10)
    assert "error" not in result, result.get("error")
    assert result["row"] == row_a.id


class _SlowLLM(llm.FakeLLM):
    def __init__(self, entered: threading.Event, leave: threading.Event) -> None:
        super().__init__()
        self.entered, self.leave = entered, leave

    def complete(self, system, messages, max_tokens=1024, tier="standard"):
        self.entered.set()
        self.leave.wait(10)
        return super().complete(system, messages, max_tokens, tier)


@pytest.fixture
def tiny_engine(monkeypatch):
    monkeypatch.setenv("AGORA_DB_POOL_SIZE", "1")
    monkeypatch.setenv("AGORA_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("AGORA_DB_POOL_TIMEOUT", "2")
    eng = core_db.make_engine(os.environ["AGORA_TEST_DATABASE_URL"])
    yield eng
    eng.dispose()


def test_model_call_holds_no_pooled_connection(db, make_user, tiny_engine):
    """Pool of ONE connection. Before the fix the caller's connection stayed checked out during the model call, so the
    gateway's own budget transaction (and every other request) waited for the pool and timed out."""
    owner = make_user("Owner")
    entered, leave = threading.Event(), threading.Event()
    llm.set_llm(_SlowLLM(entered, leave))
    caller = Session(bind=tiny_engine, expire_on_commit=False)
    caller.execute(select(User).where(User.id == owner.id)).scalar_one()  # a route's reads: transaction open
    result: dict = {}

    def call() -> None:
        try:
            result["text"] = gateway.complete(caller, purpose="test", system="s",
                                              messages=[{"role": "user", "content": "hello"}], owner_id=owner.id)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    t = threading.Thread(target=call)
    t.start()
    try:
        assert entered.wait(10), result.get("error")
        other = Session(bind=tiny_engine)
        try:
            assert other.execute(text("select 1")).scalar_one() == 1  # the one connection is free during the call
        finally:
            other.close()
    finally:
        leave.set()
        t.join(15)
    caller.close()
    assert "error" not in result, result.get("error")
    assert result["text"].startswith("[fake-llm]")


def test_a_caller_that_wrote_keeps_its_connection(db, make_user):
    owner = make_user("Owner")
    s = core_db.session_factory()()
    try:
        s.get(User, owner.id)
        assert gateway.release_connection(s) is True  # read only: released
        s.get(User, owner.id).display_name = "Changed"
        s.flush()
        assert gateway.release_connection(s) is False  # flushed, uncommitted work: never committed by the gateway
        s.rollback()
        s.execute(select(User).where(User.id == owner.id).with_for_update())
        assert gateway.release_connection(s) is False  # a row lock is kept too
    finally:
        s.rollback()
        s.close()
    db.expire_all()
    assert db.get(User, owner.id).display_name == "Owner"
