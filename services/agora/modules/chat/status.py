"""Provisioning status for the Chats screen: is the member's chat account ready, and is the member in each group's
chat channel yet (the add runs after commit on the side-effect outbox, `agora.core.groups.CHAT_ADD`)."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.groups import CHAT_ADD
from agora.core.models import User
from agora.core.sideeffects import SideEffect

log = logging.getLogger("agora.chat")


def account_status(db: Session, user_id: str) -> dict[str, Any]:
    """{"status": ready|pending|failed|unavailable, "attempts", "last_attempt_at", "can_retry"}."""
    try:
        from agora.modules.account import api as account
    except ImportError:  # account module missing: judge from the id map alone
        u = db.get(User, user_id)
        out: dict[str, Any] = {"status": "ready" if u and u.zulip_user_id else "pending", "attempts": 0,
                               "last_attempt_at": None}
    else:
        out = account.chat_provisioning(db, user_id)
    out["can_retry"] = out["status"] in ("pending", "failed")
    return out


def _open_adds(db: Session, zulip_user_id: str) -> list[SideEffect]:
    """Channel adds for this member that have not gone through: pending (in flight / backing off) or dead."""
    rows = db.scalars(select(SideEffect).where(SideEffect.kind == CHAT_ADD, SideEffect.status.in_(("pending", "dead")))
                      .order_by(SideEffect.created_at).limit(5000)).all()
    return [r for r in rows if zulip_user_id in [str(z) for z in (r.payload or {}).get("zulip_user_ids", [])]]


def channel_states(db: Session, user: User, channel_ids: list[str]) -> dict[str, str]:
    """channel id -> "ready" | "pending" | "failed". Without a chat account every channel is "pending"."""
    if not user.zulip_user_id:
        return {c: "pending" for c in channel_ids}
    states = {c: "ready" for c in channel_ids}
    for r in _open_adds(db, str(user.zulip_user_id)):
        cid = str((r.payload or {}).get("channel_id", ""))
        if cid in states:
            states[cid] = "failed" if r.status == "dead" else "pending"
    return states


def retry(db: Session, user_id: str, channel_ids: set[str]) -> dict[str, Any]:
    """Member retry: re-queue the chat account if it is not ready, and give dead channel adds a fresh attempt budget
    (the worker's `core.run_side_effects` runs them on its next pass). Only adds for `channel_ids` (the groups the
    member is in NOW) are replayed, so a retry never puts anyone back into a channel they left. Never calls the
    engine in the request."""
    out: dict[str, Any] = {"account": {"queued": False, "retry_after": 0}, "channels_requeued": 0}
    acct = account_status(db, user_id)
    if acct["can_retry"]:
        try:
            from agora.modules.account import api as account

            out["account"] = account.retry_chat_provisioning(db, user_id)
        except ImportError:
            log.warning("account module missing: chat account retry not available")
    user = db.get(User, user_id)
    if user is not None and user.zulip_user_id:
        dead = [r.id for r in _open_adds(db, str(user.zulip_user_id))
                if r.status == "dead" and str((r.payload or {}).get("channel_id", "")) in channel_ids]
        out["channels_requeued"] = sideeffects.replay_dead(db, dead) if dead else 0
    return out
