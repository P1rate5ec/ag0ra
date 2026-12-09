"""Invite links under races on Postgres (Kimi M10): a single-use link redeemed by many people at once makes exactly
one member and counts exactly one use; a multi-use link never goes past max_uses; one person redeeming the same link
from several tabs gets one membership; a revoke racing redeemers leaves a consistent count."""
from __future__ import annotations

import os
import threading

import pytest
from sqlalchemy import select

from agora.core import groups as core
from agora.core.db import session_factory
from agora.core.models import GroupMember, User
from agora.modules.groups import links
from agora.modules.groups.models import GroupInviteLink, GroupMemberRecord

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
N = 8


def _run(n: int, fn) -> list:
    barrier = threading.Barrier(n)
    out: list = [None] * n

    def worker(i: int) -> None:
        s = session_factory()()
        try:
            barrier.wait()
            out[i] = fn(s, i)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - recorded and asserted on
            s.rollback()
            out[i] = exc
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


def _setup(n_users: int, max_uses: int, cap: int = 50) -> tuple[str, str, list[str]]:
    s = session_factory()()
    try:
        admin = User(display_name="admin", age_checked=True, zulip_user_id="za")
        users = [User(display_name=f"u{i}", age_checked=True, zulip_user_id=f"zu{i}") for i in range(n_users)]
        s.add_all([admin, *users])
        s.flush()
        g = core.create_group(s, "race", admin.id, meta={"max_members": cap})
        link = links.create_link(s, g, admin.id, max_uses=max_uses)
        token = links.token_for(link)
        s.commit()
        return g.id, token, [u.id for u in users]
    finally:
        s.close()


def _members(gid: str) -> list[str]:
    with session_factory()() as s:
        return list(s.scalars(select(GroupMember.user_id).where(GroupMember.group_id == gid,
                                                                GroupMember.left_at.is_(None))))


def _uses(token: str) -> int:
    with session_factory()() as s:
        return s.get(GroupInviteLink, token.split(".")[0]).uses


def test_single_use_link_race_makes_exactly_one_member(chat):
    gid, token, uids = _setup(N, max_uses=1)
    out = _run(N, lambda db, i: links.accept(db, token, uids[i]))
    winners = [o for o in out if isinstance(o, dict)]
    assert len(winners) == 1, out
    assert all(getattr(o, "status_code", None) == 409 for o in out if not isinstance(o, dict))
    members = set(_members(gid)) & set(uids)
    assert len(members) == 1 and _uses(token) == 1
    with session_factory()() as s:
        recs = s.scalars(select(GroupMemberRecord).where(GroupMemberRecord.group_id == gid,
                                                         GroupMemberRecord.via == "invite")).all()
        assert [r.user_id for r in recs] == list(members)


def test_multi_use_link_never_exceeds_max_uses(chat):
    gid, token, uids = _setup(N, max_uses=3)
    out = _run(N, lambda db, i: links.accept(db, token, uids[i]))
    assert sum(isinstance(o, dict) for o in out) == 3
    assert len(set(_members(gid)) & set(uids)) == 3 and _uses(token) == 3


def test_capacity_holds_under_link_race(chat):
    gid, token, uids = _setup(N, max_uses=N, cap=3)  # admin + 2 seats
    out = _run(N, lambda db, i: links.accept(db, token, uids[i]))
    assert sum(isinstance(o, dict) for o in out) == 2
    assert len(_members(gid)) == 3 and _uses(token) == 2


def test_same_person_many_tabs_one_membership(chat):
    gid, token, uids = _setup(1, max_uses=5)
    out = _run(N, lambda db, i: links.accept(db, token, uids[0]))
    assert sum(isinstance(o, dict) for o in out) == 1, out
    assert _members(gid).count(uids[0]) == 1 and _uses(token) == 1


def test_revoke_racing_redeemers_is_consistent(chat):
    gid, token, uids = _setup(N - 1, max_uses=N)
    link_id = token.split(".")[0]

    def act(db, i):
        if i == 0:
            g = db.get(GroupInviteLink, link_id)
            return links.revoke_link(db, gid, link_id, g.created_by).id
        return links.accept(db, token, uids[i - 1])

    out = _run(N, act)
    joined = [o for o in out[1:] if isinstance(o, dict)]
    assert len(set(_members(gid)) & set(uids)) == len(joined) == _uses(token)
