"""Postgres races for the knotify lane (Kimi audit H8, M2, M3, M4).

Real threads, one session each, started together by a barrier. Run with
AGORA_TEST_DATABASE_URL=postgresql+psycopg://... (skipped on SQLite, which serializes writers anyway)."""
import hashlib
import os
import threading
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from agora.core import db as core_db
from agora.jobs import JOB_SESSION_KEY, JobContext
from agora.modules.bridge import router as bridge_router
from agora.modules.bridge.models import WebhookDelivery
from agora.modules.moderation import service as mod_service
from agora.modules.moderation.models import RateEvent
from agora.modules.notifications import api, emailer, mail, providers, service
from agora.modules.notifications.models import EmailOutbox, NotificationItem, PushOutbox

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


class SlowFake(providers.FakeProvider):
    """Records every provider call (thread-safe) and takes a little time, like a real HTTP call."""

    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.Lock()

    def send(self, token, msg):
        threading.Event().wait(0.02)
        with self.lock:
            return super().send(token, msg)


class SlowMail(emailer.FakeEmailSender):
    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.Lock()

    def send(self, email):
        threading.Event().wait(0.02)
        with self.lock:
            super().send(email)


@pytest.fixture
def push():
    f = SlowFake()
    providers.set_providers({"ios": f, "android": f, "web": f})
    yield f
    providers.set_providers(None)


@pytest.fixture
def mailer():
    f = SlowMail()
    emailer.set_email_sender(f)
    yield f
    emailer.set_email_sender(None)


def run_parallel(fns: list[Callable], job: bool = False) -> list:
    barrier = threading.Barrier(len(fns))
    results: list = [None] * len(fns)

    def worker(i: int, fn: Callable) -> None:
        s = core_db.session_factory()()
        if job:  # like the worker: commit points inside the job really commit
            s.info[JOB_SESSION_KEY] = JobContext("notifications.process_outbox")
        try:
            barrier.wait()
            out = fn(s)
            s.commit()
            results[i] = ("ok", out)
        except Exception as e:  # noqa: BLE001 - reported by the assertions
            s.rollback()
            results[i] = ("error", repr(e))
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i, f)) for i, f in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    return results


# ---- H8: push and e-mail outboxes ------------------------------------------------------------

def test_parallel_push_workers_send_each_row_once(db, make_user, push):
    users = [make_user(f"U{i}") for i in range(4)]
    for u in users:
        service.register_device(db, u.id, "ios", f"tok-{u.id}")
        for n in range(5):
            service.deliver(db, u.id, "x", f"n{n}")
    db.commit()
    res = run_parallel([lambda s: api.process_outbox(s)] * 6, job=True)
    assert all(r[0] == "ok" for r in res), res
    per_row = Counter(m.collapse_id for _t, m in push.sent)
    assert len(per_row) == 20 and set(per_row.values()) == {1}, per_row
    db.expire_all()
    assert {r.status for r in db.query(PushOutbox)} == {"sent"}
    assert sum(r[1]["sent"] for r in res) == 20


def test_test_send_overlapping_the_worker_sends_once(db, make_user, push):
    u = make_user()
    service.register_device(db, u.id, "ios", "tok")
    for n in range(5):
        service.deliver(db, u.id, "x", f"n{n}")
    db.commit()
    fns = [lambda s: api.process_outbox(s)] * 3 + [lambda s: service.send_test(s, u.id)] * 3
    res = run_parallel(fns, job=False)
    assert all(r[0] == "ok" for r in res), res
    db.expire_all()
    rows = db.query(PushOutbox).all()
    assert len(rows) == 8 and {r.status for r in rows} == {"sent"}
    per_row = Counter(m.collapse_id for _t, m in push.sent)
    assert len(per_row) == 8 and set(per_row.values()) == {1}, per_row


def test_parallel_email_workers_send_each_row_once(db, make_user, mailer):
    users = [make_user(f"M{i}") for i in range(3)]
    for u in users:
        for n in range(4):
            mail.queue(db, u.id, "digest", f"s{n}", "text")
    db.commit()
    now = datetime.now(UTC) + timedelta(seconds=1)
    res = run_parallel([lambda s: mail.process_email_outbox(s, now=now, durable=True)] * 5, job=True)
    assert all(r[0] == "ok" for r in res), res
    per_row = Counter(e.idempotency_key for e in mailer.sent)
    assert len(per_row) == 12 and set(per_row.values()) == {1}, per_row
    db.expire_all()
    assert {r.status for r in db.query(EmailOutbox)} == {"sent"}


def test_worker_crash_after_claim_is_recovered_once(db, make_user, push):
    """A worker claims and commits, then dies before finishing; after the lease, exactly one worker resends."""
    from agora.modules.notifications import claim

    u = make_user()
    service.register_device(db, u.id, "ios", "tok")
    service.deliver(db, u.id, "x", "hello")
    db.commit()
    row_id = db.query(PushOutbox).one().id
    dead = core_db.session_factory()()
    assert claim.claim(dead, PushOutbox, row_id, datetime.now(UTC)) is not None
    dead.commit()
    dead.close()
    later = datetime.now(UTC) + claim.LEASE + timedelta(seconds=5)
    res = run_parallel([lambda s: service.process_outbox(s, now=later, durable=True)] * 4, job=True)
    assert all(r[0] == "ok" for r in res), res
    assert [m.collapse_id for _t, m in push.sent] == [row_id]
    db.expire_all()
    row = db.get(PushOutbox, row_id)
    assert row.status == "sent" and row.attempts == 2 and row.claimed_by is None


# ---- M3: notification references and cursors -------------------------------------------------

def test_concurrent_creation_of_the_same_reference_stores_one(db, make_user):
    u = make_user()
    db.commit()
    res = run_parallel([lambda s: bool(service.deliver(s, u.id, "chat.message", "hi", ref="chat:42"))] * 8)
    assert all(r[0] == "ok" for r in res), res
    assert [r[1] for r in res].count(True) == 1
    db.expire_all()
    assert db.query(NotificationItem).filter_by(user_id=u.id, ref="chat:42").count() == 1
    assert db.query(PushOutbox).filter_by(user_id=u.id).count() == 1  # the losers queue no push either


def test_equal_timestamp_keyset_pages_on_postgres(db, make_user):
    u = make_user()
    at = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    for i in range(10):
        service.deliver(db, u.id, "x", f"t{i}", now=at)
    db.commit()
    seen, cursor = [], None
    while True:
        page = service.list_items(db, u.id, limit=3, cursor=cursor)
        seen += [i.id for i in page]
        if len(page) < 3:
            break
        cursor = service.encode_cursor(page[-1])
    assert len(seen) == len(set(seen)) == 10


# ---- M2: moderation rate limits --------------------------------------------------------------

def test_parallel_rate_limited_actions_never_exceed_the_limit(db, make_user):
    u = make_user()
    db.commit()
    res = run_parallel([lambda s: mod_service.allow_action(s, u.id, "report", 3, 3600)] * 10)
    assert all(r[0] == "ok" for r in res), res
    assert [r[1] for r in res].count(True) == 3
    db.expire_all()
    assert db.query(RateEvent).filter_by(user_id=u.id, action="report").count() == 3


def test_parallel_auto_flags_make_one_report(db):
    from agora.modules.moderation.models import Report

    res = run_parallel([lambda s: bool(mod_service.auto_flag(s, "chat_message", "m1", None, ["spam.link"]))] * 6)
    assert all(r[0] == "ok" for r in res), res
    assert [r[1] for r in res].count(True) == 1
    db.expire_all()
    assert db.query(Report).filter_by(target_id="m1").count() == 1


# ---- M4: concurrent duplicate webhook delivery -----------------------------------------------

def test_concurrent_duplicate_webhook_delivery_is_accepted_once(db):
    body = b'{"event":"status.created","object":{"id":"1"}}'
    now = datetime.now(UTC)
    res = run_parallel([lambda s: bridge_router._first_delivery(s, "mastodon", body, now)] * 6)
    assert all(r[0] == "ok" for r in res), res
    assert [r[1] for r in res].count(True) == 1
    db.expire_all()
    key = "mastodon:" + hashlib.sha256(body).hexdigest()
    assert db.query(WebhookDelivery).filter_by(key=key).count() == 1
