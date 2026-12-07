"""Functions other modules may call. None of them can return message content: the server never has it."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def has_secure_device(db: Session, user_id: str) -> bool:
    return bool(service.active_devices(db, user_id))


def export_user_data(db: Session, user_id: str) -> dict:
    """Public keys only. Messages are ciphertext held briefly for delivery; only the member's devices can read them."""
    return {"devices": [service.public_view(d) for d in service.active_devices(db, user_id)]}


PERIODIC_JOBS = [("securemsg.purge_expired", service.purge_expired, 3600)]
