"""Tickles logic: a group's hypothetical / world-building page whose canon grows only by group vote."""
from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import Tickle, TickleCanon, TickleProposal, TickleReality, TickleVote

KINDS = ("hypothetical", "worldbuilding", "scifi_real")
VISIBILITIES = ("public", "private")
EXPIRY_DAYS = 14


def threshold_for(member_count: int) -> int:
    """Yes votes needed. Half the group (at least 2) up to 10 members, then 5 + ceil(sqrt(n - 10)); never above n."""
    n = max(member_count, 0)
    need = max(2, math.ceil(0.5 * n)) if n <= 10 else 5 + math.ceil(math.sqrt(n - 10))
    return max(1, min(need, n))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite hands back naive datetimes


def _check_text(*texts: str) -> None:
    try:
        from agora.modules.moderation import api as mod
    except Exception:  # noqa: BLE001 - moderation module missing: degrade to no filter
        return
    for text in texts:
        try:
            allowed, reasons = mod.check_text(text)
        except Exception:  # noqa: BLE001 - a broken filter must not take the feature down
            allowed, reasons = True, []
        if not allowed:
            raise BadRequest("text not allowed: " + ", ".join(reasons))


def _blocked(db: Session, a: str, b: str) -> bool:
    if a == b:
        return False
    try:
        from agora.modules.moderation import api as mod
    except Exception:  # noqa: BLE001 - moderation module missing: degrade to no block list
        return False
    try:
        return bool(mod.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001 - a broken block check fails closed
        return True


def voters(db: Session, group_id: str) -> list[str]:
    """Current human members: the only people who can vote, so the only ones the threshold counts."""
    return groups.member_ids(db, group_id, humans_only=True)


def get_tickle(db: Session, tickle_id: str, user_id: str) -> Tickle:
    """The tickle if `user_id` may see it. Private tickles (and blocked authors) look like 404 to outsiders."""
    t = db.get(Tickle, tickle_id)
    if t is None:
        raise NotFound("tickle not found")
    outsider = not groups.is_member(db, t.group_id, user_id)
    if outsider and (t.visibility != "public" or _blocked(db, user_id, t.created_by)):
        raise NotFound("tickle not found")
    return t


def create_tickle(db: Session, user_id: str, group_id: str, title: str, premise: str, kind: str, visibility: str) -> Tickle:
    if kind not in KINDS:
        raise BadRequest(f"kind must be one of {', '.join(KINDS)}")
    if visibility not in VISIBILITIES:
        raise BadRequest("visibility must be public or private")
    if not groups.is_member(db, group_id, user_id):
        raise NotFound("group not found")  # do not reveal groups the caller is not in
    _check_text(title, premise)
    t = Tickle(group_id=group_id, created_by=user_id, title=title.strip(), premise=premise.strip(), kind=kind, visibility=visibility)
    db.add(t)
    db.flush()
    events.publish(db, "tickles.created", {"tickle_id": t.id, "group_id": group_id, "created_by": user_id,
                                           "kind": kind, "visibility": visibility})
    return t


def list_tickles(db: Session, user_id: str, group_id: str | None = None, visibility: str | None = None) -> list[Tickle]:
    mine = [g.id for g in groups.groups_of(db, user_id)]
    stmt = select(Tickle).where(or_(Tickle.visibility == "public", Tickle.group_id.in_(mine)))
    if group_id:
        stmt = stmt.where(Tickle.group_id == group_id)
    if visibility:
        stmt = stmt.where(Tickle.visibility == visibility)
    rows = db.execute(stmt.order_by(Tickle.created_at.desc(), Tickle.id).limit(200)).scalars().all()
    return [t for t in rows if t.group_id in mine or not _blocked(db, user_id, t.created_by)]


def canon(db: Session, tickle_id: str) -> list[TickleCanon]:
    return list(db.execute(select(TickleCanon).where(TickleCanon.tickle_id == tickle_id)
                           .order_by(TickleCanon.position)).scalars().all())


def reality_meter(db: Session, tickle_id: str) -> dict[str, Any]:
    scores = list(db.execute(select(TickleReality.score).where(TickleReality.tickle_id == tickle_id)).scalars().all())
    return {"median": float(statistics.median(scores)) if scores else None, "count": len(scores)}


def rate_reality(db: Session, tickle_id: str, user_id: str, score: int) -> dict[str, Any]:
    t = get_tickle(db, tickle_id, user_id)
    if t.kind != "scifi_real":
        raise BadRequest("the reality meter is only for scifi_real tickles")
    if not groups.is_member(db, t.group_id, user_id):
        raise Forbidden("only group members can rate")
    row = db.execute(select(TickleReality).where(TickleReality.tickle_id == t.id, TickleReality.user_id == user_id)).scalar_one_or_none()
    if row is None:
        db.add(TickleReality(tickle_id=t.id, user_id=user_id, score=score))
    else:
        row.score = score
    db.flush()
    return reality_meter(db, t.id)


def propose(db: Session, tickle_id: str, user_id: str, text: str, parent_canon_id: str | None = None) -> TickleProposal:
    t = get_tickle(db, tickle_id, user_id)
    text = text.strip()
    if not text:
        raise BadRequest("text is empty")
    _check_text(text)
    if parent_canon_id:
        parent = db.get(TickleCanon, parent_canon_id)
        if parent is None or parent.tickle_id != t.id:
            raise BadRequest("parent_canon_id is not an entry of this tickle's canon")
    user = db.get(User, user_id)
    p = TickleProposal(tickle_id=t.id, proposer_id=user_id, by_agent=bool(user and user.is_agent), text=text,
                       parent_canon_id=parent_canon_id or None)
    db.add(p)
    db.flush()
    events.publish(db, "tickles.proposal_created", {"proposal_id": p.id, "tickle_id": t.id, "group_id": t.group_id,
                                                    "proposer_id": user_id, "by_agent": p.by_agent})
    return p


def list_proposals(db: Session, tickle_id: str, user_id: str, status: str | None = None) -> list[TickleProposal]:
    t = get_tickle(db, tickle_id, user_id)
    if status and status not in ("open", "accepted", "rejected"):
        raise BadRequest("status must be open, accepted or rejected")
    stmt = select(TickleProposal).where(TickleProposal.tickle_id == t.id)
    if status:
        stmt = stmt.where(TickleProposal.status == status)
    return list(db.execute(stmt.order_by(TickleProposal.created_at, TickleProposal.id)).scalars().all())


def counts(db: Session, p: TickleProposal, voter_ids: list[str] | None = None) -> tuple[int, int]:
    """(yes, no). While open only current human members count; once closed the recorded votes stand."""
    stmt = select(TickleVote.user_id, TickleVote.vote).where(TickleVote.proposal_id == p.id)
    rows = db.execute(stmt).all()
    if voter_ids is not None:
        allowed = set(voter_ids)
        rows = [r for r in rows if r[0] in allowed]
    return sum(1 for r in rows if r[1] == "yes"), sum(1 for r in rows if r[1] == "no")


def _accept(db: Session, t: Tickle, p: TickleProposal) -> None:
    last = db.execute(select(func.max(TickleCanon.position)).where(TickleCanon.tickle_id == t.id)).scalar() or 0
    entry = TickleCanon(tickle_id=t.id, position=last + 1, proposal_id=p.id, author_id=p.proposer_id, by_agent=p.by_agent,
                        text=p.text, parent_canon_id=p.parent_canon_id)
    db.add(entry)
    db.flush()
    p.status, p.close_reason, p.closed_at, p.canon_id = "accepted", "threshold", utcnow(), entry.id
    db.flush()
    events.publish(db, "tickles.proposal_accepted", {"proposal_id": p.id, "tickle_id": t.id, "group_id": t.group_id,
                                                     "canon_id": entry.id, "position": entry.position,
                                                     "proposer_id": p.proposer_id})
    notify(db, p.proposer_id, "tickles.proposal_accepted", "Your proposal joined the canon",
           f"The group voted your addition into \"{t.title}\".", {"tickle_id": t.id, "proposal_id": p.id, "canon_id": entry.id})


def _reject(db: Session, t: Tickle, p: TickleProposal, reason: str, now: datetime | None = None) -> None:
    p.status, p.close_reason, p.closed_at = "rejected", reason, now or utcnow()
    db.flush()
    events.publish(db, "tickles.proposal_rejected", {"proposal_id": p.id, "tickle_id": t.id, "group_id": t.group_id,
                                                     "proposer_id": p.proposer_id, "reason": reason})


def _settle(db: Session, t: Tickle, p: TickleProposal) -> None:
    ids = voters(db, t.group_id)
    need = threshold_for(len(ids))
    yes, no = counts(db, p, ids)
    if yes >= need:
        _accept(db, t, p)
    elif len(ids) - no < need:  # even if everyone left said yes it could not pass
        _reject(db, t, p, "outvoted")


def is_expired(p: TickleProposal, now: datetime | None = None) -> bool:
    return _aware(p.created_at) + timedelta(days=EXPIRY_DAYS) <= _aware(now or utcnow())


def vote(db: Session, proposal_id: str, user_id: str, value: str) -> TickleProposal:
    p = db.get(TickleProposal, proposal_id)
    if p is None:
        raise NotFound("proposal not found")
    t = get_tickle(db, p.tickle_id, user_id)  # 404 for people who cannot see the tickle
    if value not in ("yes", "no"):
        raise BadRequest("vote must be yes or no")
    user = db.get(User, user_id)
    if user is None or user.is_agent:
        raise Forbidden("AI agents cannot vote")
    if not groups.is_member(db, t.group_id, user_id):
        raise Forbidden("only group members can vote")
    if p.status == "open" and is_expired(p):
        _reject(db, t, p, "expired")
        return p
    if p.status != "open":
        raise Conflict("voting on this proposal is closed")
    row = db.execute(select(TickleVote).where(TickleVote.proposal_id == p.id, TickleVote.user_id == user_id)).scalar_one_or_none()
    if row is None:
        db.add(TickleVote(proposal_id=p.id, user_id=user_id, vote=value))
    else:
        row.vote = value
    db.flush()
    _settle(db, t, p)
    return p


def expire_due(db: Session, now: datetime | None = None) -> int:
    """Reject open proposals older than 14 days. Safe to call from any periodic job; returns how many were closed."""
    now = _aware(now or utcnow())
    cutoff = now - timedelta(days=EXPIRY_DAYS)
    rows = db.execute(select(TickleProposal).where(TickleProposal.status == "open")).scalars().all()
    n = 0
    for p in rows:
        if _aware(p.created_at) > cutoff:
            continue
        t = db.get(Tickle, p.tickle_id)
        if t is None:
            continue
        _reject(db, t, p, "expired", now)
        n += 1
    return n


def canon_view(c: TickleCanon) -> dict[str, Any]:
    return {"id": c.id, "tickle_id": c.tickle_id, "position": c.position, "text": c.text, "author_id": c.author_id,
            "by_agent": c.by_agent, "proposal_id": c.proposal_id, "parent_canon_id": c.parent_canon_id,
            "status": "accepted", "created_at": c.created_at.isoformat()}


def proposal_view(db: Session, p: TickleProposal, t: Tickle | None = None, user_id: str | None = None) -> dict[str, Any]:
    t = t or db.get(Tickle, p.tickle_id)
    ids = voters(db, t.group_id) if t else []
    yes, no = counts(db, p, ids if p.status == "open" else None)
    my = None
    if user_id:
        my = db.execute(select(TickleVote.vote).where(TickleVote.proposal_id == p.id, TickleVote.user_id == user_id)).scalar_one_or_none()
    return {"id": p.id, "tickle_id": p.tickle_id, "proposer_id": p.proposer_id, "by_agent": p.by_agent, "text": p.text,
            "parent_canon_id": p.parent_canon_id, "status": p.status, "close_reason": p.close_reason or None,
            "yes": yes, "no": no, "threshold": threshold_for(len(ids)), "member_count": len(ids), "my_vote": my,
            "canon_id": p.canon_id, "created_at": p.created_at.isoformat(),
            "expires_at": (_aware(p.created_at) + timedelta(days=EXPIRY_DAYS)).isoformat(),
            "closed_at": p.closed_at.isoformat() if p.closed_at else None}


def tickle_view(db: Session, t: Tickle, user_id: str | None = None, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"id": t.id, "group_id": t.group_id, "title": t.title, "premise": t.premise, "kind": t.kind,
                           "visibility": t.visibility, "status": t.status, "created_by": t.created_by,
                           "created_at": t.created_at.isoformat(),
                           "is_member": bool(user_id and groups.is_member(db, t.group_id, user_id))}
    if full:
        n = len(voters(db, t.group_id))
        out.update(canon=[canon_view(c) for c in canon(db, t.id)], threshold=threshold_for(n), member_count=n,
                   reality_meter=reality_meter(db, t.id))
    return out
