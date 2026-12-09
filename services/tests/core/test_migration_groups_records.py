"""Merge migration c4d5e6f7a8b9: the safety lane's origins and removals move into `groups_member_records`.

Builds a throwaway SQLite database at the two pre-merge heads, writes rows the way each lane's code did, upgrades,
and checks every row landed where the unified model reads it. Then downgrades and checks the old tables come back.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from tests.core.test_migrations import _alembic

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S.%f")


def test_origins_and_removals_move_into_member_records(tmp_path):
    path = tmp_path / "merge.db"
    url = f"sqlite+pysqlite:///{path}"
    for target in ("f2a3b4c5d6e7", "a7c3e9f1d2b4"):
        res = _alembic(url, "upgrade", target)
        assert res.returncode == 0, res.stderr[-2000:]
    con = sqlite3.connect(path)
    mem = "INSERT INTO group_members (id, group_id, user_id, role, joined_at, left_at) VALUES (?,?,?,?,?,?)"
    ori = "INSERT INTO groups_member_origins (id, group_id, user_id, via, by_user_id, chosen, created_at) VALUES (?,?,?,?,?,?,?)"
    rem = ("INSERT INTO groups_removals (id, group_id, user_id, removed_by, created_at, lifted_at, lifted_by) "
           "VALUES (?,?,?,?,?,?,?)")
    rec = ("INSERT INTO groups_member_records (id, group_id, user_id, state, via, by_user_id, link_id, acted_by, "
           "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)")
    # g1: kid joined by own request (safety lane only), helper added directly; an old origin for a past membership
    con.execute(mem, ("m1", "g1", "kid", "member", _ts(T0), None))
    con.execute(ori, ("o1", "g1", "kid", "join_request", "host", 1, _ts(T0)))
    con.execute(mem, ("m2", "g1", "helper", "member", _ts(T0), None))
    con.execute(ori, ("o2", "g1", "helper", "direct", "host", 0, _ts(T0)))
    con.execute(mem, ("m3", "g1", "back", "member", _ts(T0 + timedelta(days=5)), None))
    con.execute(ori, ("o3", "g1", "back", "join_request", "host", 1, _ts(T0)))  # earlier membership: stale
    # g1: removed (not lifted), removed then lifted, and removed but already banned by the other lane
    con.execute(rem, ("r1", "g1", "kicked", "host", _ts(T0), None, None))
    con.execute(rem, ("r2", "g1", "forgiven", "host", _ts(T0), _ts(T0 + timedelta(days=1)), "host"))
    con.execute(rem, ("r3", "g1", "banned", "host", _ts(T0), None, None))
    con.execute(rec, ("x1", "g1", "banned", "banned", "unknown", None, None, "admin2", _ts(T0), _ts(T0)))
    # g2: both lanes wrote for the same join (link join by groupsearch; origin with chosen from safety)
    con.execute(mem, ("m4", "g2", "linker", "member", _ts(T0), None))
    con.execute(rec, ("x2", "g2", "linker", "member", "invite", "host", "lnk1", None, _ts(T0), _ts(T0)))
    con.execute(ori, ("o4", "g2", "linker", "invite", "host", 1, _ts(T0)))
    con.commit()
    con.close()

    res = _alembic(url, "upgrade", "head")
    assert res.returncode == 0, res.stderr[-2000:]
    con = sqlite3.connect(path)
    rows = {(g, u): (s, v, b, link, c, a) for g, u, s, v, b, link, c, a in con.execute(
        "SELECT group_id, user_id, state, via, by_user_id, link_id, chosen, acted_by FROM groups_member_records")}
    assert rows[("g1", "kid")] == ("member", "request", "host", None, 1, None)
    assert rows[("g1", "helper")] == ("member", "added", "host", None, 0, None)
    assert ("g1", "back") not in rows  # the old origin never describes the current membership
    assert rows[("g1", "kicked")][0] == "removed" and rows[("g1", "kicked")][5] == "host"
    assert ("g1", "forgiven") not in rows
    assert rows[("g1", "banned")][0] == "banned" and rows[("g1", "banned")][5] == "admin2"
    assert rows[("g2", "linker")] == ("member", "invite", "host", "lnk1", 1, None)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "groups_member_origins" not in tables and "groups_removals" not in tables
    con.close()

    res = _alembic(url, "downgrade", "f2a3b4c5d6e7")
    assert res.returncode == 0, res.stderr[-2000:]
    con = sqlite3.connect(path)
    origins = {(g, u): (v, c) for g, u, v, c in con.execute(
        "SELECT group_id, user_id, via, chosen FROM groups_member_origins")}
    assert origins[("g1", "kid")] == ("join_request", 1) and origins[("g1", "helper")] == ("direct", 0)
    removed = {(g, u) for g, u in con.execute("SELECT group_id, user_id FROM groups_removals")}
    assert {("g1", "kicked"), ("g1", "banned")} <= removed
    con.close()
