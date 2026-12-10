"""Engine-side account state (audit C6): ban, suspend, deactivate, unban and reactivate on the chat and feed engines.

Nothing here calls an engine inside the caller's transaction. A lifecycle change records one side-effect row per
engine (`account.remote_state`, payload {user_id, target}); after commit (and from the worker, with backoff) the
handler reads the account's CURRENT status and converges that engine to it:
- status banned / deactivated -> chat user deactivated, feed account suspended;
- status banned / deactivated, or the age check not passed (third-pass N5) -> off, as above;
- status active / pending -> chat user reactivated, feed account unsuspended (when the bridge supports it);
- status deleted -> nothing (erasure.py owns chat scrub and feed deletion).
Because the handler applies the current state, rows may run late, twice or out of order (ban, then unban, then a
retry of the ban row) and still converge. A failing engine call raises, so the row is retried and, after
sideeffects.MAX_ATTEMPTS, marked dead; the job `account.reconcile_engines` re-queues an engine whose latest row is
dead, so the engine is driven to the account's state until it succeeds. `status(db, user_id)` reports per engine
"in_sync" only when the latest row is done: nothing claims the engines are updated before they are.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.auth import age_passed
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.ids import new_id
from agora.core.models import User

from .membership import is_minor

log = logging.getLogger("agora.account.remote")
KIND = "account.remote_state"
TARGETS = ("chat", "feed")
OFF_STATUSES = ("banned", "deactivated")


def _key_prefix(user_id: str, target: str) -> str:
    return f"{KIND}:{user_id}:{target}:"


def _engine_id(user: User, target: str) -> str | None:
    return user.zulip_user_id if target == "chat" else user.mastodon_account_id


def _has_target(user: User, target: str) -> bool:
    """Queue a row for this engine? The feed also when no account is linked but the member has an e-mail: the
    engine makes the account at the first single sign-on, so one may exist that Agora never linked (third-pass N1).
    The handler looks it up by exact e-mail at run time."""
    if _engine_id(user, target):
        return True
    return target == "feed" and bool(user.email) and not user.is_agent


def _feed_ids(user: User) -> list[str]:
    """The linked feed account, or the unlinked accounts with exactly this member's e-mail (bridge lookup)."""
    if user.mastodon_account_id:
        return [user.mastodon_account_id]
    finder = getattr(get_social_bridge(), "find_accounts", None)
    if finder is None or not user.email:
        return []
    return [str(a["id"]) for a in finder(email=user.email)]


def sync(db: Session, user: User) -> list[str]:
    """Queue convergence of every engine the account exists on to its current status. Returns the row ids.

    Each call adds a fresh row (the key carries a nonce): a row already running may have read the previous status,
    so deduping on a pending row could lose the newest change."""
    out: list[str] = []
    for target in TARGETS:
        if not _has_target(user, target):
            continue
        rid = sideeffects.enqueue(db, KIND, {"user_id": user.id, "target": target},
                                  key=_key_prefix(user.id, target) + new_id())
        if rid:
            out.append(rid)
    return out


def apply(db: Session, user_id: str, target: str) -> str:
    """Side-effect handler body: make `target` match the account's current status. Raises on engine failure."""
    user = db.get(User, user_id)
    if user is None or user.status == "deleted" or user.is_agent:
        return "skipped"
    # Not age-checked (never, cleared, or refused as under 13): no engine access either (third-pass audit N5).
    off = user.status in OFF_STATUSES or not age_passed(user)
    if target == "feed":
        return _apply_feed(user, off)
    engine_id = _engine_id(user, target)
    if not engine_id:
        return "skipped"
    if target == "chat":
        chat = get_chat_bridge()
        if off:
            chat.deactivate_user(engine_id)
            return "deactivated"
        fn = getattr(chat, "reactivate_user", None)
        if fn is None:
            return "unsupported"
        fn(engine_id)
        return "reactivated"
    raise ValueError("unknown engine target")


def _apply_feed(user: User, off: bool) -> str:
    ids = _feed_ids(user)
    if not ids:
        return "skipped"
    if not off and not user.mastodon_account_id and is_minor(user):
        return "held"  # a younger member's unlinked account stays suspended until they connect it (membership.py 4)
    social = get_social_bridge()
    fn = social.suspend_account if off else getattr(social, "unsuspend_account", None)
    if fn is None:
        return "unsupported"
    for engine_id in ids:
        fn(engine_id)
    return "suspended" if off else "unsuspended"


def _latest(db: Session, user_id: str, target: str) -> sideeffects.SideEffect | None:
    return db.scalar(select(sideeffects.SideEffect)
                     .where(sideeffects.SideEffect.kind == KIND,
                            sideeffects.SideEffect.key.like(_key_prefix(user_id, target) + "%"))
                     .order_by(sideeffects.SideEffect.created_at.desc(), sideeffects.SideEffect.id.desc()).limit(1))


def status(db: Session, user_id: str) -> dict[str, Any]:
    """{"chat": {...}, "feed": {...}, "in_sync": bool}. An engine is in sync when the account has no account there
    or its latest convergence row is done; "pending" (queued or retrying) and "dead" (gave up; the reconcile job
    re-queues it) are not."""
    user = db.get(User, user_id)
    out: dict[str, Any] = {}
    ok = True
    for target in TARGETS:
        row = _latest(db, user_id, target) if user is not None else None
        # No linked account, and no unfinished unlinked-feed lookup: nothing on that engine to wait for.
        if (user is None or not _engine_id(user, target)) and (row is None or row.status == "done"):
            out[target] = {"state": "no_account"}
            continue
        if row is None:
            out[target] = {"state": "in_sync"}
            continue
        state = "in_sync" if row.status == "done" else row.status
        ok = ok and state == "in_sync"
        out[target] = {"state": state, "attempts": row.attempts, "error": row.last_error}
    out["in_sync"] = ok
    return out


def reconcile(db: Session) -> dict[str, int]:
    """Job: re-queue every (account, engine) whose latest convergence row is dead."""
    dead = db.execute(select(sideeffects.SideEffect.payload).where(
        sideeffects.SideEffect.kind == KIND, sideeffects.SideEffect.status == "dead")).scalars().all()
    seen: set[tuple[str, str]] = set()
    requeued = 0
    for payload in dead:
        uid, target = str((payload or {}).get("user_id", "")), str((payload or {}).get("target", ""))
        if (uid, target) in seen or target not in TARGETS:
            continue
        seen.add((uid, target))
        latest = _latest(db, uid, target)
        user = db.get(User, uid)
        if latest is None or latest.status != "dead" or user is None or not _has_target(user, target):
            continue
        sideeffects.enqueue(db, KIND, {"user_id": uid, "target": target}, key=_key_prefix(uid, target) + new_id())
        requeued += 1
    db.flush()
    return {"requeued": requeued}
