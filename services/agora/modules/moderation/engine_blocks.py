"""Engine side of member blocks (moved out of service.py at integration, no behaviour change).

Blocks are Agora's own rows (service.block / unblock); the chat and feed engines are brought in line through the
side-effect outbox (`moderation.chat_block`, `moderation.feed_block`), with state-based handler bodies here and a
nightly reconcile that queues fixes where an engine disagrees."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.models import User

from . import safety
from .models import Block

log = logging.getLogger("agora.moderation")

CHAT_BLOCK, FEED_BLOCK = "moderation.chat_block", "moderation.feed_block"


def _enqueue_engine_block(db: Session, blocker_id: str, blocked_id: str) -> None:
    """Queue the engine side of a block or unblock (outbox: runs after commit, retried by the worker).

    The handlers (moderation/handlers.py) are state-based: they read whether the block exists when they run and set
    the engines to match, so they are idempotent and a late retry can never re-apply a block that was lifted."""
    for kind in (CHAT_BLOCK, FEED_BLOCK):
        sideeffects.enqueue(db, kind, {"blocker_id": blocker_id, "blocked_id": blocked_id},
                            key=engine_block_key(kind, blocker_id, blocked_id))


def engine_block_key(kind: str, blocker_id: str, blocked_id: str) -> str:
    return f"{kind}:{blocker_id}:{blocked_id}"


def _block_row(db: Session, blocker_id: str, blocked_id: str) -> Block | None:
    return db.execute(select(Block).where(Block.blocker_id == blocker_id, Block.blocked_id == blocked_id)).scalar_one_or_none()


def apply_chat_block(db: Session, blocker_id: str, blocked_id: str) -> None:
    """Outbox handler body. Zulip has no per-pair block, so the strongest engine control is the blocker's mute of the
    other person (Agora also refuses DMs, requests and calls between them). Raises on engine failure (retried)."""
    me, target = db.get(User, blocker_id), db.get(User, blocked_id)
    if not (me and target and me.zulip_user_id and target.zulip_user_id):
        return
    if _block_row(db, blocker_id, blocked_id) is not None:
        get_chat_bridge().set_muted(me.zulip_user_id, target.zulip_user_id, True)
    elif not safety.is_muted(db, blocker_id, blocked_id):  # a personal mute keeps the chat mute
        get_chat_bridge().set_muted(me.zulip_user_id, target.zulip_user_id, False)


def apply_feed_block(db: Session, blocker_id: str, blocked_id: str) -> None:
    """Outbox handler body: Mastodon block / unblock to match Agora. Raises on engine failure (retried)."""
    me, target = db.get(User, blocker_id), db.get(User, blocked_id)
    if not (me and target and me.mastodon_account_id and target.mastodon_account_id):
        return
    social = get_social_bridge()
    if _block_row(db, blocker_id, blocked_id) is not None:
        social.block(me.mastodon_account_id, target.mastodon_account_id)
    elif hasattr(social, "unblock"):
        social.unblock(me.mastodon_account_id, target.mastodon_account_id)


def reconcile_engine_blocks(db: Session) -> dict[str, int]:
    """Nightly: queue fixes where the chat or feed engine disagrees with Agora's blocks (reconcile module job).

    Where the bridge can list a member's engine state (`list_muted` on chat, `list_blocks` on the feed) the job
    compares and queues the missing ones, plus engine blocks Agora no longer has (the state-based handlers then lift
    them). Where it cannot, it re-queues every block whose last engine call never completed (dead, or no done row
    since the block was made), which covers failed and pre-outbox blocks. Network reads only; fixes go to the outbox."""
    out = {"checks": 0, "queued": 0, "errors": 0}
    blocks = list(db.execute(select(Block).order_by(Block.blocker_id)).scalars())
    by_blocker: dict[str, list[Block]] = {}
    for b in blocks:
        by_blocker.setdefault(b.blocker_id, []).append(b)
    chat, social = get_chat_bridge(), get_social_bridge()
    specs = ((CHAT_BLOCK, getattr(chat, "list_muted", None), "zulip_user_id"),
             (FEED_BLOCK, getattr(social, "list_blocks", None), "mastodon_account_id"))
    for kind, lister, attr in specs:
        for blocker_id, rows in by_blocker.items():
            out["checks"] += len(rows)
            me = db.get(User, blocker_id)
            if me is None or not getattr(me, attr):
                continue
            try:
                todo = (_diff_listed(db, me, rows, lister, attr) if lister is not None
                        else [r.blocked_id for r in rows if not _engine_done(db, kind, r)])
            except Exception:  # noqa: BLE001 - one member's engine read failing must not stop the run
                log.warning("block reconcile read failed for one member (%s)", kind)
                out["errors"] += 1
                continue
            for blocked_id in todo:
                if sideeffects.enqueue(db, kind, {"blocker_id": blocker_id, "blocked_id": blocked_id},
                                       key=engine_block_key(kind, blocker_id, blocked_id)):
                    out["queued"] += 1
    db.flush()
    return out


def _diff_listed(db: Session, me: User, rows: list[Block], lister: Any, attr: str) -> list[str]:
    engine = {str(x) for x in (lister(getattr(me, attr)) or [])}
    targets = {r.blocked_id: db.get(User, r.blocked_id) for r in rows}
    missing = [uid for uid, u in targets.items() if u is not None and getattr(u, attr) and str(getattr(u, attr)) not in engine]
    wanted = {str(getattr(u, attr)) for u in targets.values() if u is not None and getattr(u, attr)}
    stray = engine - wanted
    if attr == "zulip_user_id":  # chat: a personal mute legitimately mutes too
        muted = {str(getattr(u, attr)) for u in (db.get(User, m) for m in safety.muted_ids(db, me.id)) if u is not None}
        stray -= muted
    extra = list(db.execute(select(User.id).where(getattr(User, attr).in_(stray))).scalars()) if stray else []
    return missing + extra


def _engine_done(db: Session, kind: str, row: Block) -> bool:
    key = engine_block_key(kind, row.blocker_id, row.blocked_id)
    q = select(sideeffects.SideEffect.id).where(sideeffects.SideEffect.key == key,
                                                sideeffects.SideEffect.status.in_(("done", "pending")))
    if row.created_at is not None:
        q = q.where(sideeffects.SideEffect.created_at >= row.created_at)
    return db.execute(q.limit(1)).first() is not None
