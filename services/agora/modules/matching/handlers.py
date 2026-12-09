"""Event subscriptions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api, service


def _uid(payload: dict, *keys: str) -> str | None:
    for k in keys:
        if payload.get(k):
            return str(payload[k])
    return None


@subscribe("profile.updated")
def on_profile_updated(db: Session, payload: dict) -> None:
    if uid := _uid(payload, "user_id"):
        api.refresh_fingerprint(db, uid)


@subscribe("integrations.synced")
@subscribe("integrations.removed")  # a disconnect / removed claim: rebuild without the deleted works
def on_integrations_synced(db: Session, payload: dict) -> None:
    if uid := _uid(payload, "user_id"):
        api.refresh_fingerprint(db, uid)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict) -> None:
    if uid := _uid(payload, "user_id"):
        api.delete_user_data(db, uid)


@subscribe("interview.rated")
def on_interview_rated(db: Session, payload: dict) -> None:
    rater, other = _uid(payload, "rater_id"), _uid(payload, "other_id")
    if rater and other:
        service.record_outcome(db, rater, other, "fit_good" if payload.get("good_fit") else "fit_bad")


@subscribe("request.created")
@subscribe("request.sent")
def on_request_sent(db: Session, payload: dict) -> None:
    a = _uid(payload, "from_user_id", "sender_id", "requester_id")
    b = _uid(payload, "to_user_id", "recipient_id", "target_id")
    if a and b:
        service.record_outcome(db, a, b, "request_sent")


@subscribe("request.accepted")
def on_request_accepted(db: Session, payload: dict) -> None:
    a = _uid(payload, "from_user_id", "sender_id", "requester_id")
    b = _uid(payload, "to_user_id", "recipient_id", "target_id")
    if a and b:
        # recorded from the accepter's side: accepting is their decision about the requester
        service.record_outcome(db, b, a, "request_accepted")
