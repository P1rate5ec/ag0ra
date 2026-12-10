"""Agora is the only front door to the chat and feed engines (third-pass N1, N8). Callers own the transaction.

1. Sign-in role. The Keycloak realm role `agora-member` is what the chat and feed engines' sign-in requires
   (infra/keycloak/agora-realm.json, flows `agora-engine-gate *`). Agora grants it only while the account is
   eligible: a human, status "active", the sign-up age check passed. It is removed on ban, deactivation and an
   age-check reset; erasure deletes the whole sign-in identity. A ban also ends every Keycloak session.
   Nothing here calls Keycloak in the caller's transaction: `sync_role` queues a side-effect row and the handler
   converges the role to the account's CURRENT state, so rows may run late, twice or out of order.
2. Younger members' feed accounts (13-17): locked (every follow needs their approval) and not discoverable, set
   through the engine's API when the feed is linked and re-applied by a daily job, which also removes followers
   that fail the teen rule (moderation.api.teen_pair_allowed) - e.g. a follow approved in the engine's own UI.
3. Orphan sweep (backstop for the role gate and for accounts made before it existed): every local feed account
   whose e-mail is not an eligible Agora member's is suspended. Staff accounts and AGORA_FEED_SWEEP_KEEP
   (comma-separated usernames, e.g. the bridge's admin user) are never touched. AGORA_FEED_ORPHAN_SWEEP=report
   only counts; the default is "suspend". The account's own remote.sync unsuspends it once the member is eligible.
4. Hold on younger members' unlinked feed accounts (personas walk 2026-12-09: a 13-17 member who opened the feed
   site directly had an UNLOCKED account, and an unconnected adult followed it without approval). Locking and the
   teen notification policy need the member's own token, which Agora only gets when they connect the feed in Agora.
   Until then the sweep keeps such an account suspended, in every sweep mode; remote.sync never lifts that hold,
   only `feedlink.start_link` does, for the consent (and the sweep leaves it alone while that link is pending).
"""
from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.bridge import get_social_bridge
from agora.core.ids import new_id, utcnow
from agora.core.models import User

log = logging.getLogger("agora.account.membership")
MEMBER_ROLE = "agora-member"
ROLE_KIND = "account.member_role"
FEED_PRIVACY_KIND = "account.feed_privacy"


def eligible(user: User | None) -> bool:
    """May this account sign in to the chat and feed engines?"""
    return bool(user is not None and not user.is_agent and user.status == "active"
                and (user.age_checked or user.adult_confirmed))


def is_minor(user: User) -> bool:
    return bool((user.age_checked or user.adult_confirmed) and not user.adult_confirmed)


# ---- 1. sign-in role ------------------------------------------------------------------------------------------
def _role_prefix(user_id: str) -> str:
    return f"{ROLE_KIND}:{user_id}:"


def sync_role(db: Session, user_id: str) -> str | None:
    """Queue convergence of the user's sign-in role (fresh key each time: a row already running may have read the
    previous state)."""
    return sideeffects.enqueue(db, ROLE_KIND, {"user_id": user_id}, key=_role_prefix(user_id) + new_id())


def apply_role(db: Session, user_id: str) -> str:
    """Side-effect body: make the Keycloak role match the account's current state. Raises when Keycloak fails."""
    from agora.modules.security import keycloak

    user = db.get(User, user_id)
    if user is None or user.is_agent or not user.keycloak_sub or user.status == "deleted":
        return "skipped"  # deleted: erasure deletes the sign-in identity itself
    admin = keycloak.get_admin()
    setter = getattr(admin, "set_realm_role", None)
    if setter is None:
        raise RuntimeError("the Keycloak admin client cannot set roles")
    want = eligible(user)
    setter(user.keycloak_sub, MEMBER_ROLE, want)
    if user.status == "banned":
        admin.logout_all(user.keycloak_sub)  # no session left to sign in to an engine with
    return "granted" if want else "revoked"


def reconcile_roles(db: Session) -> dict[str, int]:
    """Job: re-queue users whose latest role row is dead, and backfill users that never had one (first run after
    deploy grants the role to every existing eligible member)."""
    rows = db.execute(select(sideeffects.SideEffect.key, sideeffects.SideEffect.status, sideeffects.SideEffect.created_at)
                      .where(sideeffects.SideEffect.kind == ROLE_KIND)
                      .order_by(sideeffects.SideEffect.created_at)).all()
    latest: dict[str, str] = {}
    for key, status, _ in rows:
        latest[key.removeprefix(ROLE_KIND + ":").split(":")[0]] = status
    users = db.execute(select(User.id).where(User.keycloak_sub.is_not(None), User.is_agent.is_(False),
                                             User.status != "deleted")).scalars().all()
    requeued = backfilled = 0
    for uid in users:
        state = latest.get(uid)
        if state is None:
            sync_role(db, uid)
            backfilled += 1
        elif state == "dead":
            sync_role(db, uid)
            requeued += 1
    db.flush()
    return {"backfilled": backfilled, "requeued": requeued}


# ---- 2. younger members' feed accounts ------------------------------------------------------------------------
def sync_feed_privacy(db: Session, user_id: str) -> str | None:
    return sideeffects.enqueue(db, FEED_PRIVACY_KIND, {"user_id": user_id}, key=f"{FEED_PRIVACY_KIND}:{user_id}")


# Mastodon 4.3+ NotificationPolicy (docs.joinmastodon.org/entities/NotificationPolicy): accept | filter | drop.
# Private mentions from accounts the member follows, and replies to private mentions they started, always arrive.
# Everyone the member does not follow is DROPPED, not filtered (personas walk 2026-12-09: a filtered mention from an
# unconnected adult still sat in the member's "filtered notifications", one tap away).
TEEN_NOTIFICATION_POLICY: dict[str, str] = {
    "for_private_mentions": "drop", "for_not_following": "drop", "for_not_followers": "filter",
    "for_new_accounts": "filter", "for_limited_accounts": "drop"}


def _pair_ok(db: Session, a: str, b: str) -> bool:
    """moderation.api.teen_pair_allowed; unknown (module missing or failing) means no."""
    try:
        from agora.modules.moderation.api import teen_pair_allowed

        return bool(teen_pair_allowed(db, a, b))
    except Exception:  # noqa: BLE001
        log.warning("safety_check_failed check=teen_pair")
        return False


def apply_feed_privacy(db: Session, user_id: str) -> str:
    """Side-effect body: a younger member's linked feed account is locked and not discoverable, keeps only followers
    that pass the teen rule, and has the teen notification policy. Adults' settings are left alone. Raises when the
    engine fails (retried)."""
    user = db.get(User, user_id)
    if user is None or user.is_agent or not user.mastodon_account_id or user.status == "deleted" or not is_minor(user):
        return "skipped"
    social = get_social_bridge()
    social.update_profile(user.mastodon_account_id, {"locked": True, "discoverable": False})
    removed = 0
    followers, remove = getattr(social, "followers", None), getattr(social, "remove_from_followers", None)
    if followers is not None and remove is not None:
        for acct in followers(user.mastodon_account_id):
            other = db.scalar(select(User).where(User.mastodon_account_id == str(acct)))
            if other is None or other.status != "active" or not _pair_ok(db, other.id, user.id):
                remove(user.mastodon_account_id, str(acct))
                removed += 1
    # Review safety #1: follows were gated, but anyone could still @mention or privately mention a younger member.
    # The engine's own notification policy (4.3+) drops private mentions and filters everyone the member does not
    # follow (their follows pass the teen rule). Re-applied by the daily reconcile job in case the member changed it.
    # Last, so an engine that refuses it (older than 4.3) still gets the lock and the follower clean-up; then raises.
    set_policy = getattr(social, "set_notification_policy", None)
    if set_policy is None:
        raise RuntimeError("feed bridge cannot set the notification policy")  # retried, then dead + reconciled
    set_policy(user.mastodon_account_id, dict(TEEN_NOTIFICATION_POLICY))
    return f"locked, removed {removed}, policy set"


def reconcile_feed_privacy(db: Session) -> dict[str, int]:
    """Job (daily): re-apply the younger members' feed settings (a member may have changed them in the engine)."""
    users = db.execute(select(User).where(User.mastodon_account_id.is_not(None), User.is_agent.is_(False),
                                          User.status == "active", User.adult_confirmed.is_(False),
                                          User.age_checked.is_(True))).scalars().all()
    for u in users:
        sync_feed_privacy(db, u.id)
    db.flush()
    return {"queued": len(users)}


# ---- 3. orphan sweep --------------------------------------------------------------------------------------------
def sweep_mode() -> str:
    mode = os.environ.get("AGORA_FEED_ORPHAN_SWEEP", "suspend").strip().lower()
    return mode if mode in ("suspend", "report", "off") else "suspend"


def _keep_usernames() -> set[str]:
    return {u.strip().lower() for u in os.environ.get("AGORA_FEED_SWEEP_KEEP", "").split(",") if u.strip()}


def minor_feed_held(db: Session, owner: User | None, account_id: str) -> bool:
    """Is this feed account an eligible younger member's account that Agora has not linked (section 4)? A link the
    member started and has not finished yet (consent in progress) lifts the hold until it expires."""
    if owner is None or not eligible(owner) or not is_minor(owner) or owner.mastodon_account_id == account_id:
        return False
    from .models import AccountFeedLink

    return db.scalar(select(AccountFeedLink.id).where(AccountFeedLink.user_id == owner.id,
                                                      AccountFeedLink.expires_at > utcnow())) is None


def sweep_feed_orphans(db: Session) -> dict[str, Any]:
    """Job: suspend local feed accounts that belong to no eligible Agora member, and hold younger members' unlinked
    ones (see module doc; the hold runs in every mode). Engine calls run in the worker job, outside any request; a
    failure stops the sweep (the next run continues)."""
    mode = sweep_mode()
    social = get_social_bridge()
    lister = getattr(social, "list_accounts", None)
    if lister is None:
        return {"mode": "unsupported", "orphans": 0, "suspended": 0, "minor_holds": 0}
    staff = {a["id"] for a in lister(staff_only=True)}
    keep = _keep_usernames()
    orphans: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    for a in lister():
        if a["suspended"] or a["id"] in staff or a["username"].lower() in keep:
            continue
        owner = db.scalar(select(User).where(User.mastodon_account_id == a["id"]))
        if owner is None and a["email"]:
            owner = db.scalar(select(User).where(func.lower(User.email) == a["email"].strip().lower(),
                                                 User.is_agent.is_(False)))
        if minor_feed_held(db, owner, a["id"]):
            holds.append(a)
        elif not eligible(owner) and mode != "off":
            orphans.append(a)
    for a in holds:
        social.suspend_account(a["id"])
    suspended = len(holds)
    if mode == "suspend":
        for a in orphans:
            social.suspend_account(a["id"])
            suspended += 1
    if orphans:
        log.warning("feed orphan sweep: %d account(s) without an eligible member (%s)", len(orphans), mode)
    if holds:
        log.info("feed sweep: held %d younger member account(s) not connected in Agora", len(holds))
    return {"mode": mode, "orphans": len(orphans), "suspended": suspended, "minor_holds": len(holds)}
