"""Kill switches: operator-controlled pauses for whole classes of risky actions.

A switch is on if its name is listed in env AGORA_KILL_SWITCHES (break-glass: works even when the database is
unreachable) or its row in tripwire_switches says on. Unknown names raise ValueError so a typo never silently
reads as "off".
"""
from __future__ import annotations

import logging
import os

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import TripwireSwitch

log = logging.getLogger("agora.tripwire")

SWITCHES = ("agents", "execution", "exports", "payments", "agent_grants")
ENV_VAR = "AGORA_KILL_SWITCHES"
PAUSED_DETAIL = "paused by operator"


def _check_name(name: str) -> None:
    if name not in SWITCHES:
        raise ValueError(f"unknown kill switch {name!r}; known: {', '.join(SWITCHES)}")


def env_forced() -> set[str]:
    """Switch names forced on by AGORA_KILL_SWITCHES (comma-separated). Read on every call: no restart needed
    beyond the process seeing the new environment."""
    raw = os.environ.get(ENV_VAR, "")
    names = {n.strip() for n in raw.split(",") if n.strip()}
    unknown = names - set(SWITCHES)
    if unknown:
        log.warning("ignoring unknown names in %s: %s", ENV_VAR, sorted(unknown))
    return names & set(SWITCHES)


def switch_on(db: Session, name: str) -> bool:
    _check_name(name)
    if name in env_forced():
        return True
    try:
        row = db.execute(select(TripwireSwitch.on).where(TripwireSwitch.name == name)).scalar_one_or_none()
    except SQLAlchemyError:
        # Fail open here: if the database is down the guarded action fails anyway. Operators who need a pause that
        # survives a database outage use the env var above.
        log.exception("kill switch %s: database unreachable; treating as off (use %s to force)", name, ENV_VAR)
        return False
    return bool(row)


def require_off(db: Session, name: str) -> None:
    """Raise HTTP 503 "paused by operator" when the switch is on."""
    if switch_on(db, name):
        raise HTTPException(status_code=503, detail=PAUSED_DETAIL)


def admin_ids(db: Session) -> list[str]:
    return list(db.execute(select(User.id).where(User.is_admin.is_(True), User.status == "active", User.is_agent.is_(False))).scalars())


def notify_admins(db: Session, kind: str, title: str, body: str, data: dict) -> None:
    for uid in admin_ids(db):
        notify(db, uid, kind, title, body, data)


# The switch name is an operator enum, not user text: keep it in the persisted event (the default rule drops "name").
events.register_persisted_fields("tripwire.switch_changed", ("name", "on", "previous", "actor_id", "env_forced"))


def set_switch(db: Session, name: str, on: bool, reason: str, actor_id: str) -> TripwireSwitch:
    _check_name(name)
    row = db.execute(select(TripwireSwitch).where(TripwireSwitch.name == name)).scalar_one_or_none()
    if row is None:
        row = TripwireSwitch(name=name)
        db.add(row)
    previous = bool(row.on)
    row.on, row.reason, row.set_by, row.set_at = bool(on), (reason or "")[:500], actor_id[:64], utcnow()
    db.flush()
    payload = {"name": name, "on": bool(on), "previous": previous, "reason": row.reason, "actor_id": actor_id,
               "env_forced": name in env_forced()}
    events.publish(db, "tripwire.switch_changed", payload)
    state = "ON (paused)" if on else "off (resumed)"
    notify_admins(db, "tripwire.switch", f"Kill switch '{name}' {state}", row.reason,
                  {**payload, "priority": "high"})
    return row


def status(db: Session) -> list[dict]:
    rows = {r.name: r for r in db.execute(select(TripwireSwitch)).scalars()}
    forced = env_forced()
    out = []
    for name in SWITCHES:
        r = rows.get(name)
        out.append({"name": name, "on": name in forced or bool(r and r.on), "db_on": bool(r and r.on),
                    "env_forced": name in forced, "reason": r.reason if r else "", "set_by": r.set_by if r else "",
                    "set_at": r.set_at if r else None})
    return out
