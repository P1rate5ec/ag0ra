"""OPSEC P0-1 / P1-8 / verdict P2: minimized persistence, transactional outbox, retention."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import db as core_db
from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import EventLog, EventOutbox

SECRET = "unpublished result: the catalyst is Pd-7"


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.entries: list[dict] = []
        self.fail = fail
        self.trims: list[str] = []

    def xadd(self, name, fields, maxlen=None, approximate=True):
        if self.fail:
            raise ConnectionError("down")
        assert name == events.REDIS_STREAM and maxlen and maxlen <= 10_000
        self.entries.append(fields)
        return f"{len(self.entries)}-0"

    def xtrim(self, name, minid=None, approximate=True):
        self.trims.append(minid)
        return 0


@pytest.fixture
def fake_redis():
    r = FakeRedis()
    events.set_redis(r)
    yield r
    events.set_redis(None)


def _chat_payload() -> dict:
    return {"message_id": "m1", "user_id": "u1", "sender_zulip_id": "9", "group_id": None, "channel_id": None,
            "conversation_id": "dm:9,10", "topic": "secret topic", "text": SECRET, "timestamp": 1, "is_dm": True,
            "mentioned_user_ids": [], "recipient_user_ids": ["u2"], "source": "webhook"}


def test_chat_message_persisted_without_content_but_handler_sees_it(db, fake_redis):
    seen: list[dict] = []
    handler = events.subscribe("chat.message")(lambda d, p: seen.append(p))
    try:
        events.publish(db, "chat.message", _chat_payload())
        db.commit()
    finally:
        events._handlers["chat.message"].remove(handler)
    assert seen and seen[0]["text"] == SECRET and seen[0]["is_dm"] is True
    row = db.execute(select(EventLog).where(EventLog.type == "chat.message")).scalar_one()
    assert row.payload == {"message_id": "m1", "group_id": None, "source": "webhook"}
    dumped = json.dumps(row.payload) + json.dumps(fake_redis.entries)
    for leak in (SECRET, "secret topic", "dm:9", "is_dm", "u2"):
        assert leak not in dumped


def test_default_rule_keeps_ids_enums_times_and_drops_text():
    out = events.minimize("x.unregistered", {
        "request_id": "r1", "member_ids": ["a", "b"], "kind": "intro", "status": "open", "decided_at": "2026-01-01",
        "passed": True, "position": 2, "title": "t", "body": "b", "note": "n", "email": "e@x", "name": "N",
        "query": "q", "message": "m", "extra": "free text", "data": {"overlap": ["topic"]}, "score": 0.5,
        "kind_long": "x", "status_text": "y", "user_id": {"nested": 1}})
    assert out == {"request_id": "r1", "member_ids": ["a", "b"], "kind": "intro", "status": "open",
                   "decided_at": "2026-01-01", "passed": True, "position": 2}


def test_registered_fields_and_notify():
    events.register_persisted_fields("t.custom", ("doc_id", "doi"))
    try:
        assert events.minimize("t.custom", {"doc_id": "d", "doi": "10.1/x", "text": "no"}) == {"doc_id": "d", "doi": "10.1/x"}
    finally:
        events._specs.pop("t.custom")
    assert events.minimize("notify", {"user_id": "u", "kind": "k", "title": SECRET, "body": SECRET,
                                      "data": {"x": SECRET}}) == {"user_id": "u", "kind": "k"}


def test_rollback_sends_nothing(db, fake_redis):
    events.publish(db, "t.rolled", {"thing_id": "1"})
    db.rollback()
    assert fake_redis.entries == []
    assert db.execute(select(EventOutbox)).first() is None
    db.commit()  # a later commit must not resend anything
    assert fake_redis.entries == []


def test_nothing_sent_before_commit_then_delivered_once(db, fake_redis):
    eid = events.publish(db, "t.ok", {"thing_id": "1", "text": SECRET})
    assert fake_redis.entries == []
    db.commit()
    assert len(fake_redis.entries) == 1
    entry = fake_redis.entries[0]
    assert entry["id"] == eid and entry["type"] == "t.ok" and json.loads(entry["payload"]) == {"thing_id": "1"}
    with core_db.session_factory()() as s:
        row = s.execute(select(EventOutbox)).scalar_one()
        assert (row.status, row.attempts, row.event_id) == ("delivered", 1, eid)
        assert events.relay_outbox(s)["delivered"] == 0  # the worker does not resend
        s.commit()
    assert len(fake_redis.entries) == 1


def test_retry_then_dead_letter(db, fake_redis):
    fake_redis.fail = True
    events.publish(db, "t.retry", {"thing_id": "1"})
    db.commit()  # after-commit relay fails: stays pending, attempt counted
    row = db.execute(select(EventOutbox)).scalar_one()
    db.refresh(row)
    assert (row.status, row.attempts, row.last_error) == ("pending", 1, "ConnectionError")
    fake_redis.fail = False
    assert events.relay_outbox(db)["delivered"] == 1
    db.commit()
    assert len(fake_redis.entries) == 1

    fake_redis.fail = True
    events.publish(db, "t.dead", {"thing_id": "2"})
    db.commit()
    for _ in range(events.MAX_ATTEMPTS):
        events.relay_outbox(db)
        db.commit()
    dead = db.execute(select(EventOutbox).where(EventOutbox.type == "t.dead")).scalar_one()
    assert (dead.status, dead.attempts) == ("dead", events.MAX_ATTEMPTS)
    fake_redis.fail = False
    assert events.relay_outbox(db)["delivered"] == 0  # dead letters are not retried


def test_no_outbox_rows_without_redis(db):
    events.publish(db, "t.local", {"thing_id": "1"})
    db.commit()
    assert db.execute(select(EventOutbox)).first() is None
    assert events.relay_outbox(db) == {"delivered": 0, "failed": 0, "dead": 0}


def test_retention_purges_only_old_rows(db, fake_redis, monkeypatch):
    monkeypatch.setenv("AGORA_EVENT_RETENTION_DAYS", "7")
    now = utcnow()
    old, new = now - timedelta(days=8), now - timedelta(days=6)
    db.add_all([EventLog(type="t.a", payload={}, created_at=old), EventLog(type="t.b", payload={}, created_at=new),
                EventLog(type="group.created", payload={"group_id": "g"}, created_at=old - timedelta(days=400)),
                EventOutbox(event_id="e1", type="t.a", payload={}, status="delivered", attempts=1, last_error="",
                            created_at=old),
                EventOutbox(event_id="e2", type="t.b", payload={}, status="delivered", attempts=1, last_error="",
                            created_at=new)])
    db.commit()
    res = events.purge_expired(db, now=now)
    db.commit()
    assert res["event_log"] == 1 and res["outbox"] == 1
    assert sorted(e.type for e in db.execute(select(EventLog)).scalars()) == ["group.created", "t.b"]
    assert [o.event_id for o in db.execute(select(EventOutbox)).scalars()] == ["e2"]
    assert fake_redis.trims and fake_redis.trims[0].endswith("-0")


def test_failing_handler_counted_and_logged_without_content(db, caplog):
    def boom(d, p):
        raise ValueError(p["text"])

    events.subscribe("t.boom")(boom)
    try:
        before = sum(v for k, v in events.handler_failures.items() if k.startswith("t.boom:"))
        events.publish(db, "t.boom", {"text": SECRET})
    finally:
        events._handlers["t.boom"].remove(boom)
    assert sum(v for k, v in events.handler_failures.items() if k.startswith("t.boom:")) == before + 1
    assert "boom" in caplog.text and "ValueError" in caplog.text and SECRET not in caplog.text


def test_jobs_registered():
    from agora import jobs

    names = {j.name: j for j in jobs.all_jobs()}
    assert names["events.relay_outbox"].available and names["events.purge_expired"].available
