"""Functions other modules may call. See README.md.

Other modules import this lazily and treat ImportError as "switch off":

    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        tw = None
    if tw is not None:
        tw.require_off(db, "exports")   # HTTP 503 "paused by operator" when on
"""
from __future__ import annotations

from typing import Any

from fastapi import Depends
from sqlalchemy.orm import Session

from agora.core.db import get_db

from . import decoys, honeytokens, switches
from .switches import PAUSED_DETAIL, SWITCHES  # noqa: F401  (re-exported)


def switch_on(db: Session, name: str) -> bool:
    """True if kill switch `name` is on (env AGORA_KILL_SWITCHES or DB). Names: agents, execution, exports,
    payments, agent_grants. Unknown names raise ValueError."""
    return switches.switch_on(db, name)


def require_off(db: Session, name: str) -> None:
    """Raise HTTPException(503, "paused by operator") when kill switch `name` is on."""
    switches.require_off(db, name)


def set_switch(db: Session, name: str, on: bool, reason: str, actor_id: str) -> dict[str, Any]:
    """Turn a switch on/off. Publishes "tripwire.switch_changed" and notifies every admin."""
    row = switches.set_switch(db, name, on, reason, actor_id)
    return {"name": row.name, "on": row.on, "reason": row.reason, "set_by": row.set_by, "set_at": row.set_at}


def check_presented_token(db: Session, raw_token: str | None, context: dict[str, Any] | None = None) -> bool:
    """True if `raw_token` is a honeytoken; the hit is recorded, admins alerted and the safe response applied.
    context keys (all optional): ip, path, user_agent, user_id, agent_id. The caller must still reject the token.
    Costs no database work unless the token is shaped like a decoy (agt_, agk_, AKIA, whsec_, OpenSSH key)."""
    return honeytokens.check_presented_token(db, raw_token, context)


def looks_like_decoy(raw_token: str | None) -> bool:
    """Pure string check (no DB): could this token be a honeytoken? Lets hot paths skip all tripwire work."""
    return honeytokens.looks_like_decoy(raw_token)


def mark_decoy_group(db: Session, group_id: str, label: str, actor_id: str) -> None:
    decoys.mark(db, group_id, label, actor_id)


def is_decoy_group(db: Session, group_id: str | None) -> bool:
    return decoys.is_decoy(db, group_id)


def record_decoy_access(db: Session, group_id: str, action: str, context: dict[str, Any] | None = None) -> bool:
    """Call on reads/exports of group content: records a hit (and alerts) when the group is a decoy."""
    return decoys.record_access(db, group_id, action, context)


def exports_open(db: Session = Depends(get_db)) -> None:
    """Route dependency for EVERY route that hands out a bulk copy of data (account export, module exports, export
    downloads): 503 "paused by operator" while the "exports" switch is on (third-pass audit N15). A honeytoken hit
    turns that switch on (honeytokens.FREEZE_ON_HIT). tests/tripwire/test_switch_coverage.py fails on a route whose
    path says "export" without it."""
    switches.require_off(db, "exports")
