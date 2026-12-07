"""Outside Ear routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import conversations as conv
from . import service
from .models import Adviser

router = APIRouter(prefix="/outsideear", tags=["outsideear"])


class AdviserIn(BaseModel):
    topics: list[str] = Field(min_length=1, max_length=20)
    monthly_capacity: int = Field(default=2, ge=1, le=20)
    active: bool = True


class RequestIn(BaseModel):
    situation: str = Field(min_length=1, max_length=4000)
    topics: str = Field(min_length=1, max_length=500)
    named_parties: list[str] = Field(default_factory=list, max_length=20)


class RespondIn(BaseModel):
    accept: bool


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class ReportIn(BaseModel):
    reason: str = Field(default="abuse", max_length=200)
    close: bool = False


class ThanksIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    count_on_profile: bool = False
    reveal_identity_ack: bool = False


@router.get("/resources")
def resources():
    return {"framing": service.FRAMING, "crisis": service.CRISIS}


@router.put("/adviser")
def volunteer(body: AdviserIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return service.adviser_view(service.volunteer(db, p.user_id, body.topics, body.monthly_capacity, body.active))


@router.get("/adviser/me")
def adviser_me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    adv = db.execute(select(Adviser).where(Adviser.user_id == p.user_id)).scalar_one_or_none()
    if adv is None:
        raise NotFound(service.NOT_FOUND)
    return service.adviser_view(adv)


@router.post("/requests", status_code=201)
def create_request(body: RequestIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    req = service.create_request(db, p.user_id, body.situation, body.topics, body.named_parties)
    return service.request_view(db, req)


@router.get("/requests")
def my_requests(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.my_requests(db, p.user_id)


@router.get("/requests/{request_id}")
def get_request(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.request_view(db, service.get_own_request(db, p.user_id, request_id))


@router.post("/requests/{request_id}/close")
def close_request(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    service.close_request(db, p.user_id, request_id)
    return {"status": "closed"}


@router.get("/offers")
def offers(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.offers_for(db, p.user_id)


@router.post("/offers/{offer_id}/respond")
def respond(offer_id: str, body: RespondIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return conv.respond_offer(db, p.user_id, offer_id, body.accept)


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.conversation_view(db, p.user_id, conv_id)


@router.post("/conversations/{conv_id}/messages", status_code=201)
def post_message(conv_id: str, body: MessageIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return conv.post_message(db, p.user_id, conv_id, body.body)


@router.post("/conversations/{conv_id}/close")
def close(conv_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    conv.close(db, p.user_id, conv_id)
    return {"status": "closed"}


@router.post("/conversations/{conv_id}/report")
def report(conv_id: str, body: ReportIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.report(db, p.user_id, conv_id, body.reason, body.close)


@router.post("/conversations/{conv_id}/thanks", status_code=201)
def thanks(conv_id: str, body: ThanksIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return conv.thank(db, p.user_id, conv_id, body.text, body.count_on_profile, body.reveal_identity_ack)
