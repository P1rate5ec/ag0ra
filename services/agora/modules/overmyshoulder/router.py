"""Routes for helpers (registry, on-call toggle, pings) and requesters (request, session, rating, fallbacks)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service
from .api import helper_view, request_view
from .models import HelpRequest, Ping

router = APIRouter(prefix="/overmyshoulder", tags=["overmyshoulder"])


class Window(BaseModel):
    days: list[int] = Field(default_factory=lambda: list(range(7)))
    start: str = Field(pattern=r"^\d{2}:\d{2}$")
    end: str = Field(pattern=r"^\d{2}:\d{2}$")


class HelperIn(BaseModel):
    skills_text: str = Field(default="", max_length=2000)
    instruments: list[str] = Field(default_factory=list, max_length=30)
    languages: list[str] = Field(default_factory=lambda: ["en"], max_length=10)
    timezone: str = "UTC"
    windows: list[Window] = Field(default_factory=list, max_length=14)
    active: bool = True


class OnCallIn(BaseModel):
    minutes: int = Field(ge=0, le=service.MAX_ON_CALL_MINUTES)


class RequestIn(BaseModel):
    instrument: str = Field(min_length=1, max_length=200)
    problem: str = Field(min_length=1, max_length=300)
    urgency: str = "normal"
    languages: list[str] = Field(default_factory=list, max_length=5)


class ConsentIn(BaseModel):
    consent: bool


class RateIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=1000)
    give_assist: bool = False


@router.get("/notices")
def notices() -> dict:
    return service.NOTICES


@router.put("/helper")
def put_helper(body: HelperIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    h = service.upsert_helper(db, p.user_id, body.skills_text, body.instruments, body.languages, body.timezone,
                              [w.model_dump() for w in body.windows], body.active)
    return helper_view(h)


@router.get("/helper")
def get_helper(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    h = service.get_helper(db, p.user_id)
    if h is None:
        raise NotFound("not registered as a helper")
    return helper_view(h)


@router.delete("/helper", status_code=204)
def delete_helper(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    h = service.get_helper(db, p.user_id)
    if h is not None:
        db.delete(h)


@router.post("/helper/on-call")
def on_call(body: OnCallIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    """'On call now' toggle with auto-expiry (max 4 h); minutes=0 turns it off."""
    return helper_view(service.set_on_call(db, p.user_id, body.minutes))


@router.post("/requests", status_code=201)
def create(body: RequestIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    req = service.create_request(db, p.user_id, body.instrument, body.problem, body.urgency, body.languages)
    return request_view(req, p.user_id)


@router.get("/requests/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(HelpRequest).where(HelpRequest.requester_id == p.user_id)
                      .order_by(HelpRequest.created_at.desc()).limit(50)).scalars()
    return [request_view(service.advance(db, r), p.user_id) for r in rows]


@router.get("/pings")
def pings(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    """Requests I was pinged for that are still open, plus my matched sessions."""
    rows = db.execute(select(Ping).where(Ping.helper_id == p.user_id, Ping.status.in_(("pinged", "accepted")))
                      .order_by(Ping.created_at.desc()).limit(50)).scalars().all()
    out = []
    for ping in rows:
        req = db.get(HelpRequest, ping.request_id)
        if req and req.state in ("dispatching", "matched"):
            out.append({**request_view(req, p.user_id), "ping_status": ping.status})
    return out


def _visible(db: Session, request_id: str, user_id: str) -> HelpRequest:
    req = db.get(HelpRequest, request_id)
    if req is None or (user_id not in (req.requester_id, req.helper_id) and service.ping_of(db, req, user_id) is None):
        raise NotFound("request not found")
    return req


@router.get("/requests/{request_id}")
def get_one(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return request_view(service.advance(db, _visible(db, request_id, p.user_id)), p.user_id)


@router.post("/requests/{request_id}/accept")
def accept(request_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    req = service.accept(db, request_id, p.user_id)
    return {**request_view(req, p.user_id), "session": service.session_for(db, req.id, p.user_id)}


@router.post("/requests/{request_id}/decline")
def decline(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    service.decline(db, request_id, p.user_id)
    return {"declined": True}


@router.get("/requests/{request_id}/session")
def session(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.session_for(db, request_id, p.user_id)


@router.post("/requests/{request_id}/recording-consent")
def recording(request_id: str, body: ConsentIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    req = service.set_recording_consent(db, request_id, p.user_id, body.consent)
    return {"recording_allowed": service.recording_allowed(req)}


@router.post("/requests/{request_id}/complete")
def complete(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return request_view(service.complete(db, request_id, p.user_id), p.user_id)


@router.post("/requests/{request_id}/no-show")
def no_show(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return request_view(service.no_show(db, request_id, p.user_id), p.user_id)


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return request_view(service.cancel(db, request_id, p.user_id), p.user_id)


@router.post("/requests/{request_id}/rate")
def rate(request_id: str, body: RateIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.rate(db, request_id, p.user_id, body.stars, body.note, body.give_assist)


@router.get("/requests/{request_id}/fallbacks")
def fallbacks(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return service.fallbacks(db, request_id, p.user_id)


@router.post("/requests/{request_id}/fallback/secondopinion", status_code=201)
def to_secondopinion(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.to_secondopinion(db, request_id, p.user_id)
