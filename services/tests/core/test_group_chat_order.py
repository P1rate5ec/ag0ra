"""Review finding 2: chat channel membership side effects decide add vs remove from Agora's membership when they
run, one open row per (group, user), so a delayed add retried after a leave never puts an ex-member back
(ported from the reviewer's probe_chat_order.py)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.groups import CHAT_ADD, CHAT_REMOVE, add_member, chat_sync_key, create_group, remove_member
from agora.core.ids import utcnow
from agora.core.sideeffects import SideEffect


@pytest.fixture
def flaky(chat, monkeypatch):
    state = {"down": False}
    real_add, real_remove = chat.add_channel_members, chat.remove_channel_members

    def add(ch, ids):
        if state["down"]:
            raise ConnectionError("engine down")
        real_add(ch, ids)

    def remove(ch, ids):
        if state["down"]:
            raise ConnectionError("engine down")
        real_remove(ch, ids)

    monkeypatch.setattr(chat, "add_channel_members", add)
    monkeypatch.setattr(chat, "remove_channel_members", remove)
    return state


def _members(chat, group) -> list[str]:
    return chat.channels[group.zulip_channel_id]["members"]


def _later(db) -> None:
    sideeffects.run_pending(db, now=utcnow() + timedelta(days=1))
    db.commit()


def test_delayed_add_retried_after_leave_does_not_readd(db, make_user, chat, flaky):
    ann, bo = make_user("Ann"), make_user("Bo")
    g = create_group(db, "G", ann.id)
    db.commit()
    flaky["down"] = True
    add_member(db, g.id, bo.id)
    db.commit()  # after-commit add fails: pending, retried later
    assert bo.zulip_user_id not in _members(chat, g)
    flaky["down"] = False
    remove_member(db, g.id, bo.id)
    db.commit()  # leave runs now
    _later(db)  # the worker's retry pass
    assert bo.zulip_user_id not in _members(chat, g)
    rows = db.scalars(select(SideEffect).where(SideEffect.key == chat_sync_key(g.id, bo.id))).all()
    assert all(r.status == "done" for r in rows)


def test_stale_add_row_removes_when_member_left(db, make_user, chat):
    """Even without superseding (a row queued by the old code path, or a race), the handler follows membership."""
    ann, bo = make_user("Ann"), make_user("Bo")
    g = create_group(db, "G", ann.id)
    add_member(db, g.id, bo.id)
    sideeffects.drain(db)
    remove_member(db, g.id, bo.id)
    sideeffects.drain(db)
    sideeffects.enqueue(db, CHAT_ADD, {"group_id": g.id, "user_id": bo.id, "channel_id": g.zulip_channel_id,
                                       "zulip_user_ids": [bo.zulip_user_id]})
    sideeffects.drain(db)
    assert bo.zulip_user_id not in _members(chat, g)


def test_delayed_remove_retried_after_rejoin_keeps_member(db, make_user, chat, flaky):
    ann, bo = make_user("Ann"), make_user("Bo")
    g = create_group(db, "G", ann.id)
    add_member(db, g.id, bo.id)
    db.commit()
    assert bo.zulip_user_id in _members(chat, g)
    flaky["down"] = True
    remove_member(db, g.id, bo.id)
    db.commit()  # remove fails, pending
    flaky["down"] = False
    add_member(db, g.id, bo.id)
    db.commit()
    _later(db)
    assert bo.zulip_user_id in _members(chat, g)
    stale_remove = db.scalars(select(SideEffect).where(SideEffect.kind == CHAT_REMOVE)).all()
    assert [r.last_error for r in stale_remove] == ["superseded"]


def test_legacy_rows_without_ids_still_run(db, make_user, chat):
    ann = make_user("Ann")
    g = create_group(db, "G", ann.id)
    sideeffects.enqueue(db, CHAT_ADD, {"channel_id": g.zulip_channel_id, "zulip_user_ids": ["zx"]})
    sideeffects.drain(db)
    assert "zx" in _members(chat, g)
