"""A leaked decoy in a retry loop must not flood: repeats within the window fold into one hit (no new event, admin
notification or freeze), and a switch an operator turned off after the decoy's first hit is not re-frozen by it."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from agora.core.models import EventLog
from agora.modules.tripwire import honeytokens, switches
from agora.modules.tripwire.models import TripwireHit


def _count(db, model, *where) -> int:
    return db.execute(select(func.count()).select_from(model).where(*where)).scalar_one()


def _setup(db, admin) -> str:
    _, secret = honeytokens.mint(db, "agent_token", "fake .env", admin.id)
    db.flush()
    return secret["token"]


def test_repeats_within_window_fold_into_one_hit(db, admin, monkeypatch):
    calls: list[str] = []
    real_notify = switches.notify_admins
    monkeypatch.setattr(switches, "notify_admins", lambda db, kind, *a: (calls.append(kind), real_notify(db, kind, *a)))
    tok = _setup(db, admin)
    for _ in range(25):
        assert honeytokens.check_presented_token(db, tok, {"path": "/x"}) is True
    hits = db.execute(select(TripwireHit)).scalars().all()
    assert len(hits) == 1 and hits[0].response["repeats"] == 24
    assert _count(db, EventLog, EventLog.type == "tripwire.hit") == 1
    assert calls.count("tripwire.hit") == 1 and calls.count("tripwire.switch") == 3  # three switches (N15: agents too) frozen once


def test_new_window_records_a_fresh_hit(db, admin):
    tok = _setup(db, admin)
    honeytokens.check_presented_token(db, tok, {})
    first = db.execute(select(TripwireHit)).scalar_one()
    first.created_at = first.created_at - honeytokens.DEDUPE_WINDOW - timedelta(seconds=1)
    db.flush()
    honeytokens.check_presented_token(db, tok, {})
    assert _count(db, TripwireHit) == 2


def test_operator_unfreeze_after_first_hit_is_respected(db, admin):
    tok = _setup(db, admin)
    honeytokens.check_presented_token(db, tok, {})
    assert switches.switch_on(db, "exports") and switches.switch_on(db, "agent_grants")
    first = db.execute(select(TripwireHit)).scalar_one()
    first.created_at = first.created_at - timedelta(hours=1)  # first hit an hour ago
    db.flush()
    switches.set_switch(db, "exports", False, "triaged, decoy rotated", admin.id)  # operator resumes after triage
    switches.set_switch(db, "agent_grants", False, "triaged", admin.id)
    honeytokens.check_presented_token(db, tok, {})  # same decoy again, new window
    assert _count(db, TripwireHit) == 2
    assert not switches.switch_on(db, "exports") and not switches.switch_on(db, "agent_grants")
    latest = db.execute(select(TripwireHit).order_by(TripwireHit.created_at.desc())).scalars().first()
    assert latest.response["frozen"] == [] and any("not re-frozen" in r for r in latest.response["recommendations"])


def test_other_decoy_still_freezes_after_operator_unfreeze(db, admin):
    tok_a = _setup(db, admin)
    honeytokens.check_presented_token(db, tok_a, {})
    switches.set_switch(db, "exports", False, "triaged", admin.id)
    tok_b = _setup(db, admin)  # a different decoy, first hit after the unfreeze: a new incident
    honeytokens.check_presented_token(db, tok_b, {})
    assert switches.switch_on(db, "exports")


def test_repeat_with_new_agent_still_revokes_it(db, admin, monkeypatch):
    revoked: list[str] = []
    monkeypatch.setattr(honeytokens, "_revoke_agent", lambda db, a: (revoked.append(a), {"agent_id": a, "revoked": True})[1])
    tok = _setup(db, admin)
    for agent in ("ag1", "ag1", "ag2", "ag2"):
        honeytokens.check_presented_token(db, tok, {"agent_id": agent})
    assert revoked == ["ag1", "ag2"] and _count(db, TripwireHit) == 1
