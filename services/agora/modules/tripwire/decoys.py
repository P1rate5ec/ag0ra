"""Decoy (canary) groups. A group id marked here holds only fabricated content; no real member is ever in it, so
any join, invite, update or export touching it is recorded as a hit and alerts admins. No automatic freeze for
decoy hits (they are lower confidence than a honeytoken): alert + recommendation only.

Reads of decoy content are not seen here (that would need hooks in the groups/chat modules); see
docs/security/DECEPTION.md for the design. Other modules can call `api.record_decoy_access` on reads/exports.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events

from . import switches
from .honeytokens import _ip_parts
from .models import TripwireDecoyGroup, TripwireHit


def mark(db: Session, group_id: str, label: str, actor_id: str) -> TripwireDecoyGroup:
    row = db.execute(select(TripwireDecoyGroup).where(TripwireDecoyGroup.group_id == group_id)).scalar_one_or_none()
    if row is None:
        row = TripwireDecoyGroup(group_id=group_id, label=label[:200], created_by=actor_id[:64])
        db.add(row)
        db.flush()
        events.publish(db, "tripwire.decoy_marked", {"group_id": group_id, "actor_id": actor_id})
    return row


def unmark(db: Session, group_id: str, actor_id: str) -> bool:
    row = db.execute(select(TripwireDecoyGroup).where(TripwireDecoyGroup.group_id == group_id)).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    db.flush()
    events.publish(db, "tripwire.decoy_unmarked", {"group_id": group_id, "actor_id": actor_id})
    return True


def is_decoy(db: Session, group_id: str | None) -> bool:
    if not group_id:
        return False
    return db.execute(select(TripwireDecoyGroup.id).where(TripwireDecoyGroup.group_id == group_id)).first() is not None


def record_access(db: Session, group_id: str, action: str, context: dict[str, Any] | None = None) -> bool:
    """Record a hit if `group_id` is a decoy. Returns True when it was."""
    if not is_decoy(db, group_id):
        return False
    ctx = context or {}
    ip_prefix, ip_hash = _ip_parts(ctx.get("ip"))
    hit = TripwireHit(source="decoy_group", decoy_group_id=group_id, placement=f"decoy group: {action}"[:200],
                      ip_prefix=ip_prefix, ip_hash=ip_hash, path=str(ctx.get("path") or "")[:300],
                      user_agent=str(ctx.get("user_agent") or "")[:300], actor_user_id=ctx.get("user_id"),
                      response={"recommendations": ["review who touched this decoy group and how they found it"]})
    db.add(hit)
    db.flush()
    payload = {"hit_id": hit.id, "decoy_group_id": group_id, "action": action, "user_id": ctx.get("user_id")}
    events.publish(db, "tripwire.hit", payload)
    switches.notify_admins(db, "tripwire.hit", "Decoy group touched", f"Action: {action}", {**payload, "priority": "high"})
    return True
