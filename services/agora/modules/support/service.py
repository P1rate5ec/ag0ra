"""Support tickets: members and signed-out visitors write in, staff answer. Free-speech policy: no content filter,
only length limits and a daily cap."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.notify import notify

from .mailer import get_mailer
from .models import Message, Ticket

CATEGORIES = ("account", "security", "safety", "billing", "bug", "feature", "privacy", "other")
PRIVACY_KINDS = ("access", "correct", "delete", "withdraw_consent")
STATUSES = ("open", "waiting", "closed")
SIGNED_OUT_CATEGORIES = ("account",)
PRIVACY_DUE_DAYS = 30  # PIPEDA: answer an access request within 30 days


def _cap(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def member_daily_cap() -> int:
    return _cap("AGORA_SUPPORT_DAILY_CAP", 5)


def signed_out_daily_cap() -> int:
    return _cap("AGORA_SUPPORT_SIGNED_OUT_DAILY_CAP", 3)


def sender_key(ip: str | None) -> str:
    """Keyed hash of the sender's network prefix (/24 for IPv4, /48 for IPv6). The raw IP is never stored."""
    if not ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(ip)
        bits = 24 if addr.version == 4 else 48
        prefix = str(ipaddress.ip_network(f"{addr}/{bits}", strict=False))
    except ValueError:
        prefix = "invalid"
    key = hashlib.sha256(("agora-support-ip:" + get_settings().internal_webhook_secret).encode()).digest()
    return hmac.new(key, prefix.encode(), hashlib.sha256).hexdigest()[:32]


def _since() -> datetime:
    return utcnow() - timedelta(days=1)


def _too_many() -> HTTPException:
    return HTTPException(status_code=429, detail="You've opened several requests today. Add to an open one, or try again tomorrow.")


def _privacy_kind(category: str, privacy_kind: str | None) -> str | None:
    if category != "privacy":
        return None
    if privacy_kind not in PRIVACY_KINDS:
        raise HTTPException(status_code=422, detail=f"privacy_kind must be one of {', '.join(PRIVACY_KINDS)}")
    return privacy_kind


def _new(db: Session, *, user_id: str | None, category: str, subject: str, body: str, privacy_kind: str | None,
         email: str | None = None, key: str | None = None) -> Ticket:
    now = utcnow()
    kind = _privacy_kind(category, privacy_kind)
    t = Ticket(user_id=user_id, category=category, privacy_kind=kind, subject=subject.strip(), status="open",
               contact_email=email, sender_key=key, source="member" if user_id else "signed_out",
               last_activity_at=now, due_by=now + timedelta(days=PRIVACY_DUE_DAYS) if kind else None)
    db.add(t)
    db.flush()
    db.add(Message(ticket_id=t.id, author_id=user_id, from_staff=False, body=body.strip()))
    db.flush()
    return t


def create_ticket(db: Session, user_id: str, category: str, subject: str, body: str,
                  privacy_kind: str | None = None) -> Ticket:
    n = db.scalar(select(func.count()).select_from(Ticket).where(Ticket.user_id == user_id, Ticket.created_at >= _since()))
    if (n or 0) >= member_daily_cap():
        raise _too_many()
    return _new(db, user_id=user_id, category=category, subject=subject, body=body, privacy_kind=privacy_kind)


def create_signed_out(db: Session, ip: str | None, email: str, subject: str, body: str,
                      category: str = "account") -> Ticket:
    if category not in SIGNED_OUT_CATEGORIES:
        raise HTTPException(status_code=401, detail="Sign in to contact us about this. Signed out, we can only help with getting into your account.")
    key = sender_key(ip)
    email = email.strip().lower()
    recent = select(func.count()).select_from(Ticket).where(Ticket.source == "signed_out", Ticket.created_at >= _since())
    by_key = db.scalar(recent.where(Ticket.sender_key == key)) or 0
    by_email = db.scalar(recent.where(Ticket.contact_email == email)) or 0
    if max(by_key, by_email) >= signed_out_daily_cap():
        raise _too_many()
    return _new(db, user_id=None, category=category, subject=subject, body=body, privacy_kind=None, email=email, key=key)


def _get(db: Session, ticket_id: str) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Not found")
    return t


def get_mine(db: Session, user_id: str, ticket_id: str) -> Ticket:
    t = _get(db, ticket_id)
    if t.user_id != user_id:
        raise HTTPException(status_code=404, detail="Not found")
    return t


def list_mine(db: Session, user_id: str) -> list[Ticket]:
    q = select(Ticket).where(Ticket.user_id == user_id).order_by(Ticket.last_activity_at.desc())
    return list(db.scalars(q))


def messages(db: Session, ticket_id: str) -> list[Message]:
    return list(db.scalars(select(Message).where(Message.ticket_id == ticket_id).order_by(Message.created_at, Message.id)))


def member_reply(db: Session, user_id: str, ticket_id: str, body: str) -> Ticket:
    t = get_mine(db, user_id, ticket_id)
    db.add(Message(ticket_id=t.id, author_id=user_id, from_staff=False, body=body.strip()))
    t.status, t.closed_at, t.last_activity_at = "open", None, utcnow()  # a reply reopens a closed ticket
    db.flush()
    return t


def member_close(db: Session, user_id: str, ticket_id: str) -> Ticket:
    t = get_mine(db, user_id, ticket_id)
    t.status, t.closed_at, t.last_activity_at = "closed", utcnow(), utcnow()
    db.flush()
    return t


def queue(db: Session, status: str | None = "open", category: str | None = None) -> list[Ticket]:
    q = select(Ticket)
    if status:
        q = q.where(Ticket.status == status)
    if category:
        q = q.where(Ticket.category == category)
    # Privacy requests with a legal deadline first, then oldest activity first.
    return sorted(db.scalars(q), key=lambda t: (t.due_by is None, t.due_by or t.last_activity_at or t.created_at,
                                               t.last_activity_at or t.created_at))


def staff_reply(db: Session, staff_id: str, ticket_id: str, body: str, status: str = "waiting") -> Ticket:
    t = _get(db, ticket_id)
    db.add(Message(ticket_id=t.id, author_id=staff_id, from_staff=True, body=body.strip()))
    t.status, t.last_activity_at = status, utcnow()
    t.closed_at = utcnow() if status == "closed" else None
    db.flush()
    if t.user_id:
        notify(db, t.user_id, "support.reply", "Agora support replied", t.subject[:120], {"ticket_id": t.id})
    elif t.contact_email:
        get_mailer().send(t.contact_email, f"Re: {t.subject}", body.strip())
    return t


def set_status(db: Session, ticket_id: str, status: str) -> Ticket:
    t = _get(db, ticket_id)
    t.status, t.last_activity_at = status, utcnow()
    t.closed_at = utcnow() if status == "closed" else None
    db.flush()
    return t


def to_dict(db: Session, t: Ticket, *, staff: bool = False, with_messages: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": t.id, "category": t.category, "privacy_kind": t.privacy_kind, "subject": t.subject, "status": t.status,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "last_activity_at": t.last_activity_at.isoformat() if t.last_activity_at else None,
        "due_by": t.due_by.isoformat() if t.due_by else None,
    }
    if staff:
        out.update(user_id=t.user_id, source=t.source, contact_email=t.contact_email)
    if with_messages:
        out["messages"] = [
            {"id": m.id, "from_staff": m.from_staff, "body": m.body,
             "created_at": m.created_at.isoformat() if m.created_at else None,
             **({"author_id": m.author_id} if staff else {})}
            for m in messages(db, t.id)
        ]
    return out


def erase_user(db: Session, user_id: str) -> int:
    tickets = list(db.scalars(select(Ticket).where(Ticket.user_id == user_id)))
    for t in tickets:
        for m in messages(db, t.id):
            db.delete(m)
        db.delete(t)
    db.flush()
    return len(tickets)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return {"tickets": [to_dict(db, t, with_messages=True) for t in list_mine(db, user_id)]}
