"""Operator kill switch "payments" (tripwire module). Imported lazily so this module works without tripwire."""
from __future__ import annotations

from sqlalchemy.orm import Session


def payments_paused(db: Session) -> bool:
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    return tw.switch_on(db, "payments")


def require_payments_open(db: Session) -> None:
    """HTTP 503 "paused by operator" while the "payments" kill switch is on."""
    if payments_paused(db):
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail="paused by operator")
