"""Support routes. Members (human, past the age check) write in; staff answer from a queue; signed-out visitors may
write in only about getting into their account."""
from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_moderator
from agora.core.db import get_db
from agora.modules.account.api import MemberHuman

from . import service
from .service import CATEGORIES, PRIVACY_KINDS, STATUSES

router = APIRouter(prefix="/support", tags=["support"])

Category = Literal[CATEGORIES]  # type: ignore[valid-type]
PrivacyKind = Literal[PRIVACY_KINDS]  # type: ignore[valid-type]
Status = Literal[STATUSES]  # type: ignore[valid-type]
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


class TicketIn(BaseModel):
    category: Category
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=5000)
    privacy_kind: PrivacyKind | None = None


class SignedOutIn(BaseModel):
    email: str = Field(max_length=254)
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=5000)
    category: str = "account"

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if not EMAIL_RE.match(v.strip()):
            raise ValueError("enter an email address we can reply to")
        return v.strip()


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class StaffReplyIn(ReplyIn):
    status: Status = "waiting"


class StatusIn(BaseModel):
    status: Status


@router.get("/categories")
def categories() -> dict:
    return {"categories": list(CATEGORIES), "privacy_kinds": list(PRIVACY_KINDS),
            "signed_out_categories": list(service.SIGNED_OUT_CATEGORIES)}


@router.post("/tickets", status_code=201)
def create(body: TicketIn, p: MemberHuman, db: Session = Depends(get_db)) -> dict:
    t = service.create_ticket(db, p.user_id, body.category, body.subject, body.body, body.privacy_kind)
    return service.to_dict(db, t, with_messages=True)


@router.post("/contact", status_code=201)
def contact_signed_out(body: SignedOutIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ip = request.client.host if request.client else None
    t = service.create_signed_out(db, ip, body.email, body.subject, body.body, body.category)
    return {"id": t.id, "status": t.status, "received": True}


@router.get("/tickets")
def mine(p: MemberHuman, db: Session = Depends(get_db)) -> dict:
    return {"items": [service.to_dict(db, t) for t in service.list_mine(db, p.user_id)]}


@router.get("/tickets/{ticket_id}")
def view(ticket_id: str, p: MemberHuman, db: Session = Depends(get_db)) -> dict:
    return service.to_dict(db, service.get_mine(db, p.user_id, ticket_id), with_messages=True)


@router.post("/tickets/{ticket_id}/reply")
def reply(ticket_id: str, body: ReplyIn, p: MemberHuman, db: Session = Depends(get_db)) -> dict:
    return service.to_dict(db, service.member_reply(db, p.user_id, ticket_id, body.body), with_messages=True)


@router.post("/tickets/{ticket_id}/close")
def close(ticket_id: str, p: MemberHuman, db: Session = Depends(get_db)) -> dict:
    return service.to_dict(db, service.member_close(db, p.user_id, ticket_id))


@router.get("/queue")
def staff_queue(status: Status | None = "open", category: Category | None = None,
                _: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return {"items": [service.to_dict(db, t, staff=True) for t in service.queue(db, status, category)]}


@router.get("/queue/{ticket_id}")
def staff_view(ticket_id: str, _: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return service.to_dict(db, service._get(db, ticket_id), staff=True, with_messages=True)


@router.post("/queue/{ticket_id}/reply")
def staff_reply(ticket_id: str, body: StaffReplyIn, p: Principal = Depends(require_moderator),
                db: Session = Depends(get_db)) -> dict:
    t = service.staff_reply(db, p.user_id, ticket_id, body.body, body.status)
    return service.to_dict(db, t, staff=True, with_messages=True)


@router.post("/queue/{ticket_id}/status")
def staff_status(ticket_id: str, body: StatusIn, _: Principal = Depends(require_moderator),
                 db: Session = Depends(get_db)) -> dict:
    return service.to_dict(db, service.set_status(db, ticket_id, body.status), staff=True)
