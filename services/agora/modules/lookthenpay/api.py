"""Functions other modules may call (Look, Then Pay)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def create_listing(db: Session, seller_id: str, title: str, descriptor: dict, assertions: list[dict],
                   artifact_sha256: str, price_minor: int, currency: str = "USD") -> dict:
    return service.listing_dict(service.create_listing(db, seller_id, title, descriptor, assertions,
                                                       artifact_sha256, price_minor, currency))


def purchase_status(db: Session, purchase_id: str) -> dict:
    """No permission check: callers must check the viewer is the buyer or seller."""
    return service.to_dict(service.get_purchase(db, purchase_id))


def run_check(db: Session, purchase_id: str) -> dict:
    """System trigger (e.g. on escrow.funded): check then exchange or refund+wipe."""
    return service.to_dict(service.run_check(db, purchase_id, None))


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_user_data(db, user_id)
