from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.events import subscribe
from agora.core.models import User

from . import erasure, membership, remote, service


@subscribe("user.created")
def on_user_created(db: Session, payload: dict[str, Any]) -> None:
    """No network here: this runs inside the first request's auth dependency (audit H2)."""
    service.enqueue_provisioning(db, payload["user_id"])


@subscribe("user.age_checked")
def on_age_checked(db: Session, payload: dict[str, Any]) -> None:
    """Third-pass audit N5: the chat account is provisioned only now, and an engine account left over from before
    (an older sign-up flow) is brought back in line with the account's status."""
    service.enqueue_provisioning(db, payload["user_id"])
    user = db.get(User, payload["user_id"])
    if user is not None and (user.zulip_user_id or user.mastodon_account_id):
        remote.sync(db, user)


@sideeffects.handler(service.PROVISION_KIND)
def _provision(db: Session, payload: dict[str, Any]) -> None:
    service.provision_user(db, payload["user_id"])  # never raises; failures stay on the row for retry_failed


@sideeffects.handler(erasure.NETWORK_KIND)
def _erasure_step(db: Session, payload: dict[str, Any]) -> None:
    erasure.run_network_step(db, payload)


@sideeffects.handler(remote.KIND)
def _remote_state(db: Session, payload: dict[str, Any]) -> None:
    remote.apply(db, str(payload["user_id"]), str(payload["target"]))  # raises on engine failure: retried


@subscribe("user.banned")
def on_user_banned(db: Session, payload: dict[str, Any]) -> None:
    """The one safety layer: whoever publishes user.banned, it applies on Zulip and Mastodon (queued, retried
    until the engines match the account's status: remote.py)."""
    user = db.get(User, payload["user_id"])
    if user is not None:
        if user.status == "active":
            user.status = "banned"
        service.deactivate_everywhere(db, user)


@subscribe("user.unbanned")
def on_user_unbanned(db: Session, payload: dict[str, Any]) -> None:
    user = db.get(User, payload["user_id"])
    if user is not None:
        service.reactivate_everywhere(db, user)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    """Account's own data only. The chat, feed and Keycloak accounts are erased by erasure.py's outbox steps."""
    from .feedlink import forget_user
    from .lifecycle import forget

    forget_user(db, payload["user_id"])
    forget(db, payload["user_id"])


# ---- engine gate (third-pass N1, N8): the sign-in role and younger members' feed settings (membership.py) --------
@sideeffects.handler(membership.ROLE_KIND)
def _member_role(db: Session, payload: dict[str, Any]) -> None:
    membership.apply_role(db, str(payload["user_id"]))  # raises on Keycloak failure: retried, then dead + reconcile


@sideeffects.handler(membership.FEED_PRIVACY_KIND)
def _feed_privacy(db: Session, payload: dict[str, Any]) -> None:
    membership.apply_feed_privacy(db, str(payload["user_id"]))


@subscribe("user.age_checked")
def on_age_checked_membership(db: Session, payload: dict[str, Any]) -> None:
    """Now eligible: grant the role; lock a younger member's already linked feed; unsuspend an unlinked feed account
    that the orphan sweep suspended before the check (remote.sync applies the current status)."""
    uid = payload["user_id"]
    membership.sync_role(db, uid)
    membership.sync_feed_privacy(db, uid)
    user = db.get(User, uid)
    if user is not None and not (user.zulip_user_id or user.mastodon_account_id):  # linked: on_age_checked syncs
        remote.sync(db, user)


@subscribe("account.age_check_reset")
def on_age_check_reset(db: Session, payload: dict[str, Any]) -> None:
    """Revoked until the member checks again: the sign-in role AND the running chat and feed accounts (remote.apply
    switches an account that is not age-checked off; the next user.age_checked switches it back on)."""
    membership.sync_role(db, payload["user_id"])
    user = db.get(User, payload["user_id"])
    if user is not None:
        remote.sync(db, user)


@subscribe("account.feed_linked")
def on_feed_linked(db: Session, payload: dict[str, Any]) -> None:
    membership.sync_feed_privacy(db, payload["user_id"])


@subscribe("user.banned")
@subscribe("user.unbanned")
@subscribe("user.deactivated")
@subscribe("user.reactivated")
def on_status_changed(db: Session, payload: dict[str, Any]) -> None:
    membership.sync_role(db, payload["user_id"])  # state-based: reads the current status when it runs
