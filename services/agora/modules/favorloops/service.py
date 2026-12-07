from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import graph
from .guard import check_item
from .models import FLItem, FLLeg, FLLoop, FLMember

PROPOSAL_TTL_DAYS = 7
MIN_NOTE = 40


def _blocked_fn(db: Session):
    try:
        from agora.modules.moderation import api as mod

        return lambda a, b: mod.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001
        return lambda a, b: False


def item_dict(i: FLItem) -> dict[str, Any]:
    return {"id": i.id, "user_id": i.user_id, "kind": i.kind, "category": i.category, "title": i.title,
            "description": i.description, "tags": i.tags, "hours": i.hours, "band": i.band, "region": i.region,
            "remote_ok": i.remote_ok, "constraints": i.constraints, "status": i.status,
            "via_agent_id": i.via_agent_id, "review_reasons": i.review_reasons}


def create_item(db: Session, actor_id: str, kind: str, category: str, title: str, description: str = "",
                tags: list[str] | None = None, hours: float = 1.0, region: str = "", remote_ok: bool = True,
                constraints: dict | None = None) -> FLItem:
    if kind not in ("offer", "need"):
        raise BadRequest("kind must be offer or need")
    if not title.strip() or hours <= 0 or hours > 200:
        raise BadRequest("title and a sensible number of hours are required")
    actor = db.get(User, actor_id)
    if actor is None:
        raise NotFound("user not found")
    via_agent = actor.id if actor.is_agent else None
    owner_id = (actor.owner_user_id if actor.is_agent else actor.id) or ""
    if not owner_id:
        raise Forbidden("this agent has no human owner")
    tags = [t.strip().lower() for t in (tags or []) if t.strip()][:12]
    try:
        from agora.modules.moderation import api as mod

        ok, why = mod.check_text(f"{title} {description}")
    except Exception:  # noqa: BLE001
        ok, why = True, []
    reasons = check_item(title, description, tags, category) + ([] if ok else why)
    status = "review" if reasons else ("draft" if via_agent else "open")
    item = FLItem(user_id=owner_id, kind=kind, category=category, title=title.strip(), description=description,
                  tags=tags, hours=hours, band=graph.band_for(hours), region=region, remote_ok=remote_ok,
                  constraints=constraints or {}, embedding=embed_one(f"{title}. {description} {' '.join(tags)}"),
                  status=status, via_agent_id=via_agent, review_reasons=reasons)
    db.add(item)
    db.flush()
    if reasons and via_agent is None:
        events.publish(db, "favorloops.item_review", {"item_id": item.id, "reasons": reasons})
    return item


def _own(db: Session, item_id: str, user_id: str) -> FLItem:
    item = db.get(FLItem, item_id)
    if item is None or item.user_id != user_id:
        raise NotFound("item not found")
    return item


def approve_draft(db: Session, item_id: str, user_id: str) -> FLItem:
    item = _own(db, item_id, user_id)
    if item.status != "draft":
        raise Conflict("not a draft")
    item.status = "open"
    return item


def withdraw(db: Session, item_id: str, user_id: str) -> FLItem:
    item = _own(db, item_id, user_id)
    if item.status in ("reserved", "used"):
        raise Conflict("this item is part of a loop")
    item.status = "withdrawn"
    return item


def review(db: Session, item_id: str, moderator_id: str, approve: bool) -> FLItem:
    item = db.get(FLItem, item_id)
    if item is None or item.status != "review":
        raise NotFound("nothing to review")
    item.status = ("draft" if item.via_agent_id else "open") if approve else "rejected"
    notify(db, item.user_id, "favorloops.review", "Your Favor Loops listing was " + ("approved" if approve else "declined"),
           "", {"item_id": item.id})
    return item


def _node(i: FLItem) -> graph.Node:
    return graph.Node(i.id, i.user_id, i.category, frozenset(i.tags or []), i.hours, i.band, i.region, i.remote_ok,
                      tuple(i.embedding or ()))


def _release(db: Session, loop_id: str, keep_used: bool = False) -> None:
    for leg in db.execute(select(FLLeg).where(FLLeg.loop_id == loop_id)).scalars():
        for iid in (leg.offer_id, leg.need_id):
            it = db.get(FLItem, iid)
            if it and it.status == "reserved" and not (keep_used and leg.status == "done"):
                it.status = "open"


def expire_proposals(db: Session, now: datetime) -> int:
    old = db.execute(select(FLLoop).where(FLLoop.status == "proposed",
                                          FLLoop.created_at < now - timedelta(days=PROPOSAL_TTL_DAYS))).scalars().all()
    for lp in old:
        lp.status = "expired"
        _release(db, lp.id)
    return len(old)


def find_loops(db: Session, now: datetime | None = None) -> list[str]:
    """Nightly job. Builds the offer->need graph, proposes loops (3 preferred, then 2). Returns new loop ids."""
    now = now or utcnow()
    expire_proposals(db, now)
    items = db.execute(select(FLItem).where(FLItem.status == "open").order_by(FLItem.id)).scalars().all()
    items = [i for i in items if not i.expires_at or i.expires_at > now]
    by_id = {i.id: i for i in items}
    offers = [_node(i) for i in items if i.kind == "offer"]
    needs = [_node(i) for i in items if i.kind == "need"]
    edges = graph.build_edges(offers, needs, _blocked_fn(db))
    run_key = now.strftime("%Y%m%dT%H%M%S")
    created: list[str] = []
    for lp in graph.select_loops(edges):
        loop = FLLoop(size=len(lp.edges), score=round(lp.score, 4), run_key=run_key)
        db.add(loop)
        db.flush()
        for e in lp.edges:
            db.add(FLMember(loop_id=loop.id, user_id=e.giver))
            db.add(FLLeg(loop_id=loop.id, giver_id=e.giver, receiver_id=e.receiver, offer_id=e.offer, need_id=e.need))
            by_id[e.offer].status = "reserved"
            by_id[e.need].status = "reserved"
        db.flush()
        created.append(loop.id)
        for e in lp.edges:
            gives, gets = by_id[e.offer], next(x for x in lp.edges if x.receiver == e.giver)
            notify(db, e.giver, "favorloops.proposed", "A favor loop is proposed for you",
                   f"You give: {gives.title}. You get: {by_id[gets.need].title}. Nothing happens unless everyone accepts.",
                   {"loop_id": loop.id})
        events.publish(db, "favorloops.proposed", {"loop_id": loop.id, "size": loop.size})
    return created


def loop_view(db: Session, loop_id: str, user_id: str) -> dict[str, Any]:
    member = db.execute(select(FLMember).where(FLMember.loop_id == loop_id, FLMember.user_id == user_id)).scalar_one_or_none()
    loop = db.get(FLLoop, loop_id)
    if loop is None or member is None:
        raise NotFound("loop not found")
    legs = db.execute(select(FLLeg).where(FLLeg.loop_id == loop_id).order_by(FLLeg.id)).scalars().all()
    members = db.execute(select(FLMember).where(FLMember.loop_id == loop_id)).scalars().all()
    out_legs = []
    for lg in legs:
        offer, need = db.get(FLItem, lg.offer_id), db.get(FLItem, lg.need_id)
        out_legs.append({"id": lg.id, "giver_id": lg.giver_id, "receiver_id": lg.receiver_id, "status": lg.status,
                         "gives": offer.title if offer else "", "gets_for_receiver": need.title if need else "",
                         "you_give": lg.giver_id == user_id, "you_get": lg.receiver_id == user_id,
                         "assist_id": lg.assist_id if user_id in (lg.giver_id, lg.receiver_id) else None})
    mine = next((lg for lg in out_legs if lg["you_give"]), None)
    summary = f"You give: {mine['gives']}" if mine and mine["gives"] else f"Loop of {loop.size}"
    return {"id": loop.id, "status": loop.status, "size": loop.size, "legs": out_legs, "summary": summary,
            "accepted": {m.user_id: m.accepted for m in members},
            "notice": "No money or points are involved. Nothing starts until every participant accepts."}


def respond(db: Session, loop_id: str, user_id: str, accept: bool) -> dict[str, Any]:
    loop = db.get(FLLoop, loop_id)
    m = db.execute(select(FLMember).where(FLMember.loop_id == loop_id, FLMember.user_id == user_id)).scalar_one_or_none()
    if loop is None or m is None:
        raise NotFound("loop not found")
    if loop.status != "proposed":
        raise Conflict("this loop is no longer open for answers")
    m.accepted = accept
    db.flush()
    members = db.execute(select(FLMember).where(FLMember.loop_id == loop_id)).scalars().all()
    if not accept:
        loop.status = "declined"
        _release(db, loop_id)
        for o in members:
            if o.user_id != user_id:
                notify(db, o.user_id, "favorloops.declined", "A favor loop was declined", "", {"loop_id": loop_id})
    elif all(x.accepted for x in members):
        loop.status = "active"
        for o in members:
            notify(db, o.user_id, "favorloops.active", "Your favor loop is on", "Arrange the details with each other.",
                   {"loop_id": loop_id})
        events.publish(db, "favorloops.activated", {"loop_id": loop_id})
    return loop_view(db, loop_id, user_id)


def confirm_leg(db: Session, leg_id: str, user_id: str, status: str, note: str = "") -> dict[str, Any]:
    leg = db.get(FLLeg, leg_id)
    if leg is None or user_id not in (leg.giver_id, leg.receiver_id):
        raise NotFound("leg not found")
    loop = db.get(FLLoop, leg.loop_id)
    if loop is None or loop.status != "active":
        raise Conflict("loop is not active")
    if leg.status != "pending":
        raise Conflict("leg already closed")
    if status == "done":
        if user_id != leg.receiver_id:
            raise Forbidden("only the person who received the help can confirm it")
        if len(note.strip()) < MIN_NOTE:
            raise BadRequest(f"say what the help was and what it unblocked (at least {MIN_NOTE} characters); it becomes an assist")
        leg.status, leg.note = "done", note.strip()
        try:
            from agora.modules.assists import api as assists_api

            out = assists_api.give(db, leg.receiver_id, leg.giver_id, note.strip(), "other", loop.id)
            leg.assist_id = out["id"]
        except Exception as exc:  # noqa: BLE001 - the leg stays done even if the thank-you was refused
            leg.assist_error = str(getattr(exc, "detail", exc))[:200]
        for iid in (leg.offer_id, leg.need_id):
            it = db.get(FLItem, iid)
            if it:
                it.status = "used"
    elif status == "failed":
        leg.status, leg.note = "failed", note.strip()[:1000]
        for iid in (leg.offer_id, leg.need_id):
            it = db.get(FLItem, iid)
            if it and it.status == "reserved":
                it.status = "open"
    else:
        raise BadRequest("status must be done or failed")
    db.flush()
    legs = db.execute(select(FLLeg).where(FLLeg.loop_id == loop.id)).scalars().all()
    if all(lg.status != "pending" for lg in legs):
        loop.status = "completed"
        events.publish(db, "favorloops.completed", {"loop_id": loop.id, "failed_legs": sum(lg.status == "failed" for lg in legs)})
    return loop_view(db, loop.id, user_id)


def my_items(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(FLItem).where(FLItem.user_id == user_id).order_by(FLItem.created_at.desc())).scalars()
    return [item_dict(i) for i in rows]


def my_loops(db: Session, user_id: str) -> list[dict]:
    ids = db.execute(select(FLMember.loop_id).where(FLMember.user_id == user_id)).scalars().all()
    return [loop_view(db, i, user_id) for i in ids]


def review_queue(db: Session) -> list[dict]:
    return [item_dict(i) for i in db.execute(select(FLItem).where(FLItem.status == "review")).scalars()]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return {"items": my_items(db, user_id), "loops": my_loops(db, user_id)}


def delete_user_data(db: Session, user_id: str) -> int:
    n = 0
    loop_ids = db.execute(select(FLMember.loop_id).where(FLMember.user_id == user_id)).scalars().all()
    for lid in set(loop_ids):
        loop = db.get(FLLoop, lid)
        if loop and loop.status in ("proposed", "active"):
            loop.status = "cancelled"
            for lg in db.execute(select(FLLeg).where(FLLeg.loop_id == lid, FLLeg.status == "pending")).scalars():
                lg.status = "failed"
                lg.note = "a participant left Agora"
            _release(db, lid)
            for m in db.execute(select(FLMember).where(FLMember.loop_id == lid)).scalars():
                if m.user_id != user_id:
                    notify(db, m.user_id, "favorloops.cancelled", "A favor loop was cancelled", "A participant left.", {"loop_id": lid})
    for m in db.execute(select(FLMember).where(FLMember.user_id == user_id)).scalars():
        db.delete(m)
        n += 1
    for lg in db.execute(select(FLLeg).where(or_(FLLeg.giver_id == user_id, FLLeg.receiver_id == user_id))).scalars():
        lg.note = ""
    for it in db.execute(select(FLItem).where(FLItem.user_id == user_id)).scalars():
        db.delete(it)
        n += 1
    return n
