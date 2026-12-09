"""L2/L3: migration b7c3d9e1f4a2 backfills `unverified` by the H3 rule, reduces duplicate claims before its partial
unique index, and downgrades cleanly (throwaway SQLite file; the same statements are dialect-neutral SQLAlchemy)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[2]
BEFORE, REV = "9f4b2d7c1e85", "b7c3d9e1f4a2"
ORCID = "0000-0002-1825-0097"
NOW = "2026-12-01 00:00:00"


def _alembic(url: str, *args: str) -> None:
    res = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=SERVICES, capture_output=True, text=True,
                         env={**os.environ, "AGORA_DATABASE_URL": url}, timeout=600, check=False)
    assert res.returncode == 0, (res.stdout + res.stderr)[-2000:]


def _seed(c: sqlite3.Connection) -> None:
    for uid, orcid in (("u1", ORCID), ("u2", None), ("u3", None)):
        c.execute("INSERT INTO users (id, display_name, orcid, status, is_admin, is_agent, adult_confirmed, created_at,"
                  " updated_at) VALUES (?, ?, ?, 'active', 0, 0, 1, ?, ?)", (uid, uid, orcid, NOW, NOW))
    conns = [("c1", "u1", "orcid", ORCID), ("c2", "u1", "openalex", "A123"), ("c3", "u1", "crossref", ""),
             ("c4", "u2", "openalex", ORCID), ("c5", "u2", "github", "octo"),
             ("c6", "u3", "openalex", "A1"), ("c7", "u3", "orcid", ORCID)]
    for i, (cid, uid, source, account) in enumerate(conns):
        c.execute("INSERT INTO integrations_connections (id, user_id, source, status, account_id, consent_at, last_error,"
                  " created_at, updated_at) VALUES (?, ?, ?, 'connected', ?, ?, '', ?, ?)",
                  (cid, uid, source, account, NOW, f"2026-12-01 00:00:0{i}", NOW))
        c.execute("INSERT INTO integrations_works (id, user_id, source, external_id, title, abstract, topics,"
                  " coauthor_keys, \"references\", cited_by_count, created_at, updated_at)"
                  " VALUES (?, ?, ?, 'x', 't', '', '[]', '[]', '[]', 0, ?, ?)", (f"w{cid}", uid, source, NOW, NOW))
    c.commit()


def test_backfill_flags_and_one_claim_and_round_trip(tmp_path):
    path = tmp_path / "backfill.db"
    url = f"sqlite+pysqlite:///{path}"
    _alembic(url, "upgrade", BEFORE)
    with sqlite3.connect(path) as c:
        _seed(c)
    _alembic(url, "upgrade", REV)
    with sqlite3.connect(path) as c:
        flags = dict(c.execute("SELECT id, unverified FROM integrations_connections").fetchall())
        work_flags = dict(c.execute("SELECT id, unverified FROM integrations_works").fetchall())
        # u1 signed in with ORCID: its orcid connection is verified; an OpenAlex page or typed DOIs are not.
        # u2 typed someone's iD and has GitHub: both unverified. u3 had two claims: the later one is removed.
        assert flags == {"c1": 0, "c2": 1, "c3": 1, "c4": 1, "c5": 1, "c6": 1}
        assert work_flags == {"wc1": 0, "wc2": 1, "wc3": 1, "wc4": 1, "wc5": 1, "wc6": 1}
        try:
            c.execute("INSERT INTO integrations_connections (id, user_id, source, status, account_id, consent_at,"
                      " last_error, created_at, updated_at, unverified) VALUES ('c9', 'u2', 'orcid', 'connected', ?, ?,"
                      " '', ?, ?, 1)", (ORCID, NOW, NOW, NOW))
            raise AssertionError("second unverified claim accepted")
        except sqlite3.IntegrityError:
            pass
    _alembic(url, "downgrade", BEFORE)
    with sqlite3.connect(path) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(integrations_connections)")}
        assert "unverified" not in cols and "linked_orcid" not in cols
        assert c.execute("SELECT name FROM sqlite_master WHERE name = 'integrations_sync_quota'").fetchone() is None
    _alembic(url, "upgrade", "head")
