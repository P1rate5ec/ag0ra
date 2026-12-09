"""Review finding 3: rows of an `off` module are held without filling the worker's batch, so core retries are never
starved by a backlog of held rows."""
from __future__ import annotations

from datetime import timedelta

from agora.core import sideeffects
from agora.core.ids import utcnow


def test_held_backlog_does_not_starve_core_rows(launch, db):
    from agora.modules.escrow import payout

    ran: list[str] = []
    sideeffects.handler("core.test_probe")(lambda db, p: ran.append(p["n"]))
    try:
        held = [sideeffects.enqueue(db, payout.KIND, {"payout_id": f"p{i}"}) for i in range(30)]
        core = sideeffects.enqueue(db, "core.test_probe", {"n": "core"})
        db.flush()
        db.info.pop("agora_sideeffects_pending", None)
        # every held row is older than the core row: with a batch of 10 the old code only saw held rows
        for i, rid in enumerate(held):
            db.get(sideeffects.SideEffect, rid).created_at = utcnow() - timedelta(hours=2, minutes=i)
        db.flush()
        out = sideeffects.run_pending(db, now=utcnow() + timedelta(seconds=1), limit=10)
        assert ran == ["core"] and db.get(sideeffects.SideEffect, core).status == "done"
        assert out["held"] == 30 and out["done"] == 1
        rows = [db.get(sideeffects.SideEffect, rid) for rid in held]
        assert all(r.status == "pending" and r.attempts == 0 and r.last_error == "held: module off" for r in rows)
        # pushed back: not due again on the next pass
        assert sideeffects.run_pending(db, now=utcnow() + timedelta(seconds=2), limit=10).get("held") is None
    finally:
        sideeffects._handlers.pop("core.test_probe", None)
