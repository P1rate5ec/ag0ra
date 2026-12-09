"""Kimi H1: retention deletes only delivered outbox rows (and only done side-effect rows); dead rows replay."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import events, sideeffects
from agora.core.ids import utcnow
from agora.core.models import EventOutbox
from tests.events.test_event_privacy import FakeRedis


def _ob(event_id, status, created_at):
    return EventOutbox(event_id=event_id, type="t.x", payload={}, status=status, attempts=8 if status == "dead" else 1,
                       last_error="", created_at=created_at)


@pytest.fixture
def fake_redis():
    r = FakeRedis()
    events.set_redis(r)
    yield r
    events.set_redis(None)


def test_old_pending_processing_and_dead_rows_survive_retention(db, fake_redis, monkeypatch):
    monkeypatch.setenv("AGORA_EVENT_RETENTION_DAYS", "7")
    now = utcnow()
    old = now - timedelta(days=400)
    db.add_all([_ob("d", "delivered", old), _ob("p", "pending", old), _ob("x", "processing", old),
                _ob("dead", "dead", old)])
    db.commit()
    for _ in range(3):
        events.purge_expired(db, now=now)
        db.commit()
    left = {o.event_id: o for o in db.scalars(select(EventOutbox))}
    assert set(left) == {"p", "x", "dead"}
    stats = events.outbox_stats(db, now=now)
    assert stats["counts"]["dead"] == 1 and stats["oldest_dead_s"] >= 399 * 86400
    assert events.replay_dead(db) == 1
    db.refresh(left["dead"])
    assert left["dead"].status == "pending" and left["dead"].attempts == 0
    out = events.relay_outbox(db, now=now)
    assert out["delivered"] >= 2 and any(e["id"] == "dead" for e in fake_redis.entries)


def test_side_effect_retention_keeps_pending_and_dead(db, monkeypatch):
    monkeypatch.setenv("AGORA_SIDE_EFFECT_RETENTION_DAYS", "30")
    now = utcnow()
    old = now - timedelta(days=90)
    rows = {s: sideeffects.SideEffect(kind="t.k", key=s, payload={}, status=s, attempts=0, created_at=old,
                                      next_attempt_at=old, done_at=old if s == "done" else None)
            for s in ("done", "pending", "dead")}
    recent = sideeffects.SideEffect(kind="t.k", key="recent", payload={}, status="done", attempts=0, created_at=now,
                                    next_attempt_at=now, done_at=now)
    db.add_all([*rows.values(), recent])
    db.flush()
    assert sideeffects.purge_done(db, now) == 1
    assert sorted(r.key for r in db.scalars(select(sideeffects.SideEffect))) == ["dead", "pending", "recent"]
    assert sideeffects.replay_dead(db) == 1
    db.refresh(rows["dead"])
    assert rows["dead"].status == "pending" and rows["dead"].attempts == 0
