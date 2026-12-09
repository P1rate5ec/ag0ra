"""Nightly reconciliation: compare Agora's group membership and block state with the chat and feed engines and queue
fixes through the side-effect outbox (audit H2/M8). The job only reads from the engines; every write is an outbox
row whose handler re-checks Agora's state when it runs, so fixes are idempotent and never act on stale intent."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.bridge import get_chat_bridge
from agora.core.models import Group, GroupMember, User

log = logging.getLogger("agora.reconcile")

GROUP_CHANNEL = "reconcile.group_channel"  # side-effect kind: bring one group's chat channel in line with Agora


def _members(db: Session, group_id: str) -> tuple[dict[str, str], dict[str, str]]:
    """(active, left): user_id -> chat id. `left` holds people who left or were removed and are not members again."""
    rows = db.execute(select(GroupMember.user_id, GroupMember.left_at, User.zulip_user_id)
                      .join(User, User.id == GroupMember.user_id).where(GroupMember.group_id == group_id)).all()
    active = {uid: str(z) for uid, left_at, z in rows if left_at is None and z}
    left = {uid: str(z) for uid, left_at, z in rows if left_at is not None and z and uid not in active}
    return active, left


def sync_group_channel(db: Session, group_id: str, add: list[str] | None = None, remove: list[str] | None = None) -> None:
    """Outbox handler body. Adds active members (all, or those in `add` that are still active) and removes people who
    left (all, or those in `remove` that are still gone). Both engine calls are idempotent. Raises on engine failure."""
    group = db.get(Group, group_id)
    if group is None or not group.zulip_channel_id:
        return
    active, left = _members(db, group_id)
    to_add = [z for uid, z in active.items() if add is None or uid in add]
    to_remove = [z for uid, z in left.items() if remove is None or uid in remove]
    chat = get_chat_bridge()
    if to_add:
        chat.add_channel_members(group.zulip_channel_id, to_add)
    if to_remove:
        chat.remove_channel_members(group.zulip_channel_id, to_remove)


def reconcile_groups(db: Session) -> dict[str, Any]:
    """Queue a channel fix for each group whose engine membership differs from Agora. With a bridge that can list
    channel members (`list_channel_members`) only real differences are queued; without one every group gets an
    idempotent re-apply (add all members, remove all who left)."""
    lister = getattr(get_chat_bridge(), "list_channel_members", None)
    out: dict[str, Any] = {"groups": 0, "queued": 0, "errors": 0, "engine_listing": lister is not None}
    groups = db.execute(select(Group.id, Group.zulip_channel_id).where(Group.zulip_channel_id.is_not(None))
                        .order_by(Group.id)).all()
    for group_id, channel_id in groups:
        out["groups"] += 1
        active, left = _members(db, group_id)
        payload: dict[str, Any] = {"group_id": group_id}
        if lister is not None:
            try:
                engine = {str(z) for z in (lister(channel_id) or [])}
            except Exception:  # noqa: BLE001 - one channel failing must not stop the run
                log.warning("reconcile: could not list a group channel")
                out["errors"] += 1
                continue
            add = sorted(uid for uid, z in active.items() if z not in engine)
            remove = sorted(uid for uid, z in left.items() if z in engine)
            if not add and not remove:
                continue
            payload |= {"add": add, "remove": remove}
        elif not active and not left:
            continue
        if sideeffects.enqueue(db, GROUP_CHANNEL, payload, key=f"{GROUP_CHANNEL}:{group_id}"):
            out["queued"] += 1
    db.flush()
    return out


def _call_api(module: str, fn: str, db: Session) -> Any:
    """Other modules' reconcile hooks (their api.py); a missing module is reported, not fatal."""
    try:
        mod = __import__(f"agora.modules.{module}.api", fromlist=[fn])
    except ImportError:
        return "missing"
    func = getattr(mod, fn, None)
    return func(db) if func is not None else "missing"


def run_nightly(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Worker job `reconcile.nightly` (daily): groups, blocks (moderation.api), intro DMs (requests.api)."""
    out = {"groups": reconcile_groups(db),
           "blocks": _call_api("moderation", "reconcile_engine_blocks", db),
           "intro_dms": _call_api("requests", "reconcile_intro_dms", db)}
    log.info("reconcile run: %s", out)
    return out
