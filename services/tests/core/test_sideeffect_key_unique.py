"""Review finding 10: one pending side-effect row per key, enforced by a partial unique index; `enqueue` handles a
concurrent duplicate in a SAVEPOINT instead of failing the caller's transaction."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from agora.core import sideeffects
from agora.core.ids import new_id
from agora.core.models import JobRun
from agora.core.sideeffects import SideEffect


def test_index_rejects_a_second_pending_row_with_the_same_key(db):
    db.add(SideEffect(id=new_id(), kind="k", key="dup", payload={}, status="pending", attempts=0))
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(SideEffect(id=new_id(), kind="k", key="dup", payload={}, status="pending", attempts=0))
        db.flush()
    # done rows and empty keys are not constrained
    db.add_all([SideEffect(id=new_id(), kind="k", key="dup", payload={}, status="done", attempts=0),
                SideEffect(id=new_id(), kind="k", key="", payload={}, status="pending", attempts=0),
                SideEffect(id=new_id(), kind="k", key="", payload={}, status="pending", attempts=0)])
    db.flush()


def test_enqueue_survives_a_duplicate_the_select_did_not_see(db, monkeypatch):
    """Simulates the race: another transaction inserted the key after our SELECT. The caller's own work survives."""
    db.add(JobRun(name="caller.work"))
    db.add(SideEffect(id=new_id(), kind="k", key="race", payload={}, status="pending", attempts=0))
    db.flush()
    real = db.scalar
    monkeypatch.setattr(db, "scalar", lambda *a, **k: None)  # the dedupe SELECT sees nothing
    assert sideeffects.enqueue(db, "k", {"x": 1}, key="race") is None
    monkeypatch.setattr(db, "scalar", real)
    db.flush()
    assert db.scalar(select(func.count()).select_from(SideEffect).where(SideEffect.key == "race")) == 1
    assert db.get(JobRun, "caller.work") is not None  # only the savepoint was rolled back
    assert sideeffects.enqueue(db, "k", {}, key="other") is not None
