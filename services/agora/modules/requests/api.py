"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def are_connected(db: Session, a: str, b: str) -> bool:
    return service.are_connected(db, a, b)


def connections_of(db: Session, user_id: str) -> list[str]:
    return service.connections_of(db, user_id)


def has_pending(db: Session, a: str, b: str) -> bool:
    return service.has_pending(db, a, b)


def export_user_data(db: Session, user_id: str) -> dict:
    return service.export_user_data(db, user_id)


def create_request(db: Session, from_id: str, to_id: str, note: str = "", proposed_time=None):
    """Create a connect request on behalf of a human. Callers (agents approvals) must have the human's approval;
    all the usual checks (block, duplicates, caps, note moderation) apply. Returns the request id."""
    return service.create_request(db, from_id, to_id, note, proposed_time).id


def accept_request(db: Session, request_id: str, user_id: str) -> str:
    """Accept as the recipient (human-approved). Opens the DM; returns the interview id."""
    _req, iv = service.accept(db, request_id, user_id)
    return iv.id


def reconcile_intro_dms(db: Session) -> int:
    """Nightly reconciliation (reconcile module): re-queue intro DMs that never opened. Returns rows queued."""
    from . import intro

    return intro.reconcile_intro_dms(db)
