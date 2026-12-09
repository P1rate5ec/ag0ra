"""Mirror the public part of a profile to the chat engine and the feed engine (audit N13).

Every mirror sends EVERY mirrored key: a value that is not public (any more) is sent blank, so making a field private
later removes it from both engines instead of leaving the old text there. The call runs through the side-effect
outbox after the profile change commits (`profile.mirror`, keyed per member, idempotent: the handler reads the
profile as it is when it runs, so retries and duplicates converge on the current state). `reconcile_mirrors` re-queues
members in batches (worker job) so an engine that missed an update, or was restored from backup, is corrected.

Rollback: the handler only overwrites engine profile fields with Agora's current public values; reverting this file
restores the old "send only public keys" behaviour. Observability: failed rows stay in core_side_effects (kind
`profile.mirror`, last_error = exception type) and turn `dead` after MAX_ATTEMPTS; no profile text is logged.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.ids import utcnow
from agora.core.models import User

from .models import Profile

log = logging.getLogger("agora.profile")
KIND = "profile.mirror"
MIRRORED = ("display_name", "bio", "fields", "methods", "topics")
FEED_FIELDS = ("fields", "methods", "topics")
MAX_FEED_FIELDS = 4  # stock feed engine profile metadata slots
RECONCILE_BATCH = 200
RECONCILE_EVERY = timedelta(days=1)


def enqueue(db: Session, user_id: str) -> None:
    sideeffects.enqueue(db, KIND, {"user_id": user_id}, key=f"profile:mirror:{user_id}")


def payloads(db: Session, row: Profile, user: User) -> tuple[dict[str, Any], dict[str, Any]]:
    """(chat fields, feed fields) for the member's CURRENT public profile; non-public values are blank, not absent."""
    from .service import level_of

    pub = {f: getattr(row, f) for f in MIRRORED if level_of(row, f) == "public"}
    name = (pub.get("display_name") or "").strip() or user.display_name
    research = ", ".join([*(pub.get("fields") or []), *(pub.get("topics") or [])])
    chat = {"full_name": name, "bio": pub.get("bio") or "", "research": research}
    entries = [{"name": k.capitalize(), "value": ", ".join(pub[k])} for k in FEED_FIELDS if pub.get(k)]
    # Blank slots clear entries mirrored earlier (the engine replaces its metadata list with what is sent).
    entries += [{"name": "", "value": ""}] * (MAX_FEED_FIELDS - len(entries))
    feed = {"display_name": name, "note": pub.get("bio") or "", "fields": entries}
    return chat, feed


@sideeffects.handler(KIND)
def run(db: Session, payload: dict[str, Any]) -> None:
    uid = str(payload.get("user_id") or "")
    user = db.get(User, uid)
    row = db.execute(select(Profile).where(Profile.user_id == uid)).scalar_one_or_none()
    if user is None or row is None or user.status in ("deleted",):
        return
    from agora.core.bridge import get_chat_bridge, get_social_bridge

    chat, feed = payloads(db, row, user)
    if user.zulip_user_id:
        get_chat_bridge().update_profile(user.zulip_user_id, chat)
    if user.mastodon_account_id:
        get_social_bridge().update_profile(user.mastodon_account_id, feed)


def reconcile_mirrors(db: Session, now: Any = None) -> dict[str, int]:
    """Job (hourly): re-queue a mirror for members whose profile was last mirrored-checked over a day ago.
    Progress is kept per member in Profile.onboarding["mirror_checked"] (ISO time), so each run takes the next batch."""
    now = now or utcnow()
    cutoff = (now - RECONCILE_EVERY).isoformat()
    queued = 0
    rows = db.execute(select(Profile).order_by(Profile.updated_at, Profile.id)).scalars()
    for row in rows:
        if queued >= RECONCILE_BATCH:
            break
        checked = str((row.onboarding or {}).get("mirror_checked") or "")
        if checked and checked > cutoff:
            continue
        enqueue(db, row.user_id)
        row.onboarding = {**(row.onboarding or {}), "mirror_checked": now.isoformat()}
        queued += 1
    db.flush()
    return {"queued": queued}
