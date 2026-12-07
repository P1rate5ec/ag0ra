"""The private, expiring, encrypted-at-rest conversation between a requester and one adviser."""
from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import crypto
from . import service as s
from .models import Adviser, Conversation, EarMessage, EarRequest, Offer, Thanks

log = logging.getLogger("agora.outsideear")
CONVERSATION_DAYS = 30


def _pid() -> str:
    return "p_" + secrets.token_hex(8)


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def respond_offer(db: Session, user_id: str, offer_id: str, accept: bool) -> dict[str, Any]:
    off, req = s._live_offer(db, user_id, offer_id)
    if not accept:
        off.status = "passed"
        db.flush()
        s.offer_next(db, req)
        return {"status": "passed"}
    adv = db.execute(select(Adviser).where(Adviser.user_id == user_id)).scalar_one_or_none()
    if adv is None or not s.has_capacity(db, adv):
        raise Conflict("you have no capacity left this month")
    adviser_persona = s.require_persona(db, user_id)
    requester_persona = s.persona(db, req.requester_id)
    if requester_persona is None or s.blocked(db, user_id, req.requester_id):
        raise NotFound(s.NOT_FOUND)
    conv = Conversation(request_id=req.id, requester_id=req.requester_id, adviser_id=user_id, requester_pid=_pid(),
                        adviser_pid=_pid(), requester_persona=requester_persona, adviser_persona=adviser_persona,
                        month=utcnow().strftime("%Y-%m"), expires_at=utcnow() + timedelta(days=CONVERSATION_DAYS))
    db.add(conv)
    off.status, req.status = "accepted", "matched"
    for other in db.execute(select(Offer).where(Offer.request_id == req.id, Offer.status == "pending")).scalars():
        other.status = "withdrawn"
    db.flush()
    notify(db, req.requester_id, "outsideear.matched", "An adviser with no ties to the people you named accepted", "",
           {"conversation_id": conv.id})
    return {"status": "accepted", "conversation_id": conv.id}


def _conv_for(db: Session, user_id: str, conv_id: str) -> tuple[Conversation, str]:
    c = db.get(Conversation, conv_id)
    if c is None or user_id not in (c.requester_id, c.adviser_id):
        raise NotFound(s.NOT_FOUND)
    return c, ("requester" if user_id == c.requester_id else "adviser")


def _expired(c: Conversation) -> bool:
    return _aware(c.expires_at) < utcnow()


def purge_expired(db: Session) -> int:
    """Delete message bodies of expired conversations (run daily; also done lazily on read)."""
    n = 0
    for c in db.execute(select(Conversation).where(Conversation.expires_at < utcnow())).scalars().all():
        n += db.execute(delete(EarMessage).where(EarMessage.conversation_id == c.id)).rowcount or 0
        c.status = "closed"
    db.flush()
    return n


def conversation_view(db: Session, user_id: str, conv_id: str) -> dict[str, Any]:
    c, role = _conv_for(db, user_id, conv_id)
    if _expired(c):
        db.execute(delete(EarMessage).where(EarMessage.conversation_id == c.id))
        c.status = "closed"
        db.flush()
    me = c.requester_pid if role == "requester" else c.adviser_pid
    other_role = "adviser" if role == "requester" else "requester"
    other = {"pid": c.adviser_pid if role == "requester" else c.requester_pid, "role": other_role,
             **(c.adviser_persona if role == "requester" else c.requester_persona)}
    roles = {c.requester_pid: "requester", c.adviser_pid: "adviser"}
    msgs = db.execute(select(EarMessage).where(EarMessage.conversation_id == c.id).order_by(EarMessage.created_at)).scalars()
    req = db.get(EarRequest, c.request_id)
    return {"id": c.id, "you": {"pid": me, "role": role}, "counterpart": other,
            "topics": req.topics if req else "", "situation": crypto.dec(req.situation_enc) if req else "",
            "status": c.status, "expires_at": c.expires_at.isoformat(), "framing": s.FRAMING, "crisis": s.CRISIS,
            "messages": [{"id": m.id, "author": m.author_pid, "role": roles.get(m.author_pid, "unknown"),
                          "body": crypto.dec(m.body_enc), "created_at": m.created_at.isoformat()} for m in msgs]}


def post_message(db: Session, user_id: str, conv_id: str, body: str) -> dict[str, Any]:
    c, role = _conv_for(db, user_id, conv_id)
    if s.blocked(db, c.requester_id, c.adviser_id):
        c.status = "closed"
    if c.status != "open" or _expired(c):
        db.flush()
        raise Conflict("conversation closed")
    body = (body or "").strip()
    if not 1 <= len(body) <= 4000:
        raise BadRequest("message must be 1 to 4000 characters")
    s.check_text(body)
    if not s.rate_ok(db, user_id, "message", 60, 3600):
        raise Conflict("too many messages; slow down")
    pid = c.requester_pid if role == "requester" else c.adviser_pid
    m = EarMessage(conversation_id=c.id, author_pid=pid, body_enc=crypto.enc(body), created_at=utcnow())
    db.add(m)
    db.flush()
    notify(db, c.adviser_id if role == "requester" else c.requester_id, "outsideear.message", "New private message",
           "", {"conversation_id": c.id})
    return {"id": m.id, "author": pid}


def close(db: Session, user_id: str, conv_id: str) -> None:
    c, _ = _conv_for(db, user_id, conv_id)
    c.status = "closed"
    db.flush()


def report(db: Session, user_id: str, conv_id: str, reason: str, close_it: bool) -> dict[str, Any]:
    c, _ = _conv_for(db, user_id, conv_id)
    try:
        from agora.modules.moderation import api as mod_api

        mod_api.report(db, user_id, "other", f"outsideear_conversation:{c.id}", reason[:200] or "abuse")
    except Exception:  # noqa: BLE001
        log.warning("outsideear: moderation report failed")
    if close_it:
        c.status = "closed"
    db.flush()
    return {"reported": True}


def thank(db: Session, user_id: str, conv_id: str, text: str, count_on_profile: bool, reveal_ack: bool) -> dict[str, Any]:
    c, role = _conv_for(db, user_id, conv_id)
    if role != "requester":
        raise NotFound(s.NOT_FOUND)
    text = (text or "").strip()
    if not 1 <= len(text) <= 1000:
        raise BadRequest("thank-you must be 1 to 1000 characters")
    s.check_text(text)
    if db.execute(select(Thanks).where(Thanks.conversation_id == c.id)).scalar_one_or_none() is not None:
        raise Conflict("already thanked")
    if count_on_profile and not reveal_ack:
        raise BadRequest("an Assist on the adviser's profile shows them who you are; confirm reveal_identity_ack")
    assist = None
    if count_on_profile:
        try:
            from agora.modules.assists import api as assists_api

            assist = assists_api.give(db, c.requester_id, c.adviser_id, text, context_kind="outside_ear")
        except ImportError:
            assist = None
    db.add(Thanks(conversation_id=c.id, adviser_id=c.adviser_id, text_enc=crypto.enc(text), via_assists=assist is not None))
    db.flush()
    notify(db, c.adviser_id, "outsideear.thanks", "Someone you advised said thank you", "", {"conversation_id": c.id})
    return {"thanked": True, "assist_id": (assist or {}).get("id") if count_on_profile else None}


def delete_for_user(db: Session, user_id: str) -> None:
    convs = db.execute(select(Conversation).where((Conversation.requester_id == user_id)
                                                  | (Conversation.adviser_id == user_id))).scalars().all()
    for c in convs:
        db.execute(delete(EarMessage).where(EarMessage.conversation_id == c.id))
        db.execute(delete(Thanks).where(Thanks.conversation_id == c.id))
        db.delete(c)
    reqs = list(db.execute(select(EarRequest.id).where(EarRequest.requester_id == user_id)).scalars())
    if reqs:
        db.execute(delete(Offer).where(Offer.request_id.in_(reqs)))
        db.execute(delete(EarRequest).where(EarRequest.id.in_(reqs)))
    db.execute(delete(Offer).where(Offer.adviser_id == user_id))
    db.execute(delete(Adviser).where(Adviser.user_id == user_id))
    db.flush()
