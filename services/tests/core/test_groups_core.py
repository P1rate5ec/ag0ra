"""Audit M1 (one active membership, idempotent concurrent joins) and the core/groups.py part of H2 (channel
membership changes run after commit through the side-effect outbox)."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from agora.core import groups, sideeffects
from agora.core.db import session_factory
from agora.core.models import GroupMember


def _active(db, gid, uid) -> int:
    return db.scalar(select(func.count(GroupMember.id)).where(GroupMember.group_id == gid, GroupMember.user_id == uid,
                                                              GroupMember.left_at.is_(None)))


def test_database_refuses_a_second_active_row(db, make_user):
    a, b = make_user(), make_user()
    g = groups.create_group(db, "g", a.id)
    groups.add_member(db, g.id, b.id)
    db.add(GroupMember(group_id=g.id, user_id=b.id))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_rejoin_after_leaving_keeps_history(db, make_user):
    a, b = make_user(), make_user()
    g = groups.create_group(db, "g", a.id)
    groups.add_member(db, g.id, b.id)
    groups.remove_member(db, g.id, b.id)
    groups.add_member(db, g.id, b.id)
    db.flush()
    assert _active(db, g.id, b.id) == 1
    assert db.scalar(select(func.count(GroupMember.id)).where(GroupMember.user_id == b.id)) == 2


def test_losing_the_insert_race_returns_the_winner(db, make_user, monkeypatch):
    a, b = make_user(), make_user()
    g = groups.create_group(db, "g", a.id)
    db.commit()
    winner = GroupMember(group_id=g.id, user_id=b.id)
    db.add(winner)
    db.flush()
    calls = {"n": 0}
    real = groups.membership

    def stale_first(session, gid, uid):  # the first check runs before the other request's row is visible
        calls["n"] += 1
        return None if calls["n"] == 1 else real(session, gid, uid)

    monkeypatch.setattr(groups, "membership", stale_first)
    got = groups.add_member(db, g.id, b.id)
    assert got.id == winner.id and _active(db, g.id, b.id) == 1
    db.commit()  # the session is still usable: the failed insert was confined to its savepoint


def test_channel_changes_wait_for_commit_and_vanish_on_rollback(make_user, chat):
    a, b = make_user(), make_user()
    s = session_factory()()
    g = groups.create_group(s, "g", a.id)
    s.commit()
    groups.add_member(s, g.id, b.id)
    s.flush()
    assert chat.called("add_channel_members") == []
    s.rollback()
    s.commit()
    assert chat.called("add_channel_members") == []

    groups.add_member(s, g.id, b.id)
    s.commit()
    assert ((g.zulip_channel_id, [b.zulip_user_id]), {}) in chat.called("add_channel_members")
    groups.remove_member(s, g.id, b.id)
    assert chat.called("remove_channel_members") == []
    sideeffects.drain(s)
    assert ((g.zulip_channel_id, [b.zulip_user_id]), {}) in chat.called("remove_channel_members")
    s.close()
