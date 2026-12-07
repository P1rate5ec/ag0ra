"""Operator kill switches for Neutral Ground ("execution", "exports"), from the tripwire module (built in parallel;
when it is missing the switches count as off). A switched-on guard refuses with HTTP 503 "paused by operator"."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session


def paused(db: Session, name: str) -> bool:
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    return bool(tw.switch_on(db, name))


def refuse_if_paused(db: Session | None, name: str) -> None:
    """With db=None (callers without a session, e.g. sealed_job) a short-lived session is opened."""
    if db is None:
        try:
            import agora.modules.tripwire.api  # noqa: F401
        except ImportError:
            return
        from agora.core.db import session_factory

        with session_factory()() as own:
            on = paused(own, name)
    else:
        on = paused(db, name)
    if on:
        raise HTTPException(status_code=503, detail="paused by operator")
