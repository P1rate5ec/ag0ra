"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import keycloak, service


def security_summary(db: Session, user_id: str) -> dict[str, Any]:
    """Short status for checkup builders (e.g. a privacy checkup). Never raises when sign-in is unreachable:
    `available` is then False and the counts are unknown (None)."""
    try:
        o = service.overview(db, user_id)
    except keycloak.KeycloakUnavailable:
        return {"available": False, "two_factor": None, "passkeys": None, "recovery_codes": None,
                "sessions_count": None, "open_items": []}
    return {"available": True, "two_factor": o["two_factor"], "passkeys": o["passkeys"],
            "recovery_codes": o["recovery_codes"], "sessions_count": o["sessions_count"],
            "open_items": [i["key"] for i in o["checkup"] if not i["done"]]}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """For the account export: the coarse sign-in labels Agora keeps (no hashes)."""
    return {"known_sign_in_devices": service.known_devices(db, user_id)}


def prune_fingerprints(db: Session, now: Any = None) -> int:
    return service.prune_fingerprints(db, now=now)




def poll_keycloak_events(db: Session, now: Any = None) -> dict[str, int]:
    from . import eventfeed

    return eventfeed.poll(db, now=now)


def mark_webhook_ok(db: Session) -> None:
    """The account module calls this after a verified Keycloak webhook call (sign-in alerts are flowing)."""
    from . import eventfeed

    eventfeed.mark_ok(db, "webhook")


# Picked up by agora.jobs (module convention).
PERIODIC_JOBS = [("security.prune_fingerprints", prune_fingerprints, 86400),
                 ("security.poll_keycloak_events", poll_keycloak_events, 60)]
