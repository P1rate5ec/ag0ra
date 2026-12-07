from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service as svc
from .models import PMCheckin, PMFeedback, PMOptIn, PMPilot

router = APIRouter(prefix="/pilotmatch", tags=["pilotmatch"])


class PilotIn(BaseModel):
    title: str = Field(max_length=300)
    tool_description: str = Field(max_length=5000)
    field: str = Field(default="", max_length=200)
    method: str = Field(default="", max_length=200)
    requirements: str = Field(default="", max_length=3000)
    time_needed: str = Field(default="", max_length=200)
    offers: dict[str, Any] = Field(default_factory=dict)
    data_terms: dict[str, Any] = Field(default_factory=dict)
    target_labs: int = 5
    window_start: datetime | None = None
    window_end: datetime | None = None


class OptInIn(BaseModel):
    enabled: bool = True
    monthly_cap: int = 2


class AcceptIn(BaseModel):
    accept_terms: bool


class CheckinIn(BaseModel):
    status: str
    hours_spent: float = 0.0
    note: str = Field(default="", max_length=2000)


class FeedbackIn(BaseModel):
    outcome: str
    time_saved_hours: float = 0.0
    blockers: str = Field(default="", max_length=2000)
    comments: str = Field(default="", max_length=4000)
    publish_verdict: bool = False
    verdict_text: str = Field(default="", max_length=400)


@router.put("/groups/{group_id}/optin")
def put_optin(group_id: str, body: OptInIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    r = svc.set_optin(db, p.user_id, group_id, body.enabled, body.monthly_cap)
    return {"group_id": r.group_id, "enabled": r.enabled, "monthly_cap": r.monthly_cap}


@router.get("/groups/{group_id}/optin")
def get_optin(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    groups.require_member(db, group_id, p.user_id)
    r = db.execute(select(PMOptIn).where(PMOptIn.group_id == group_id)).scalar_one_or_none()
    return {"group_id": group_id, "enabled": bool(r and r.enabled), "monthly_cap": r.monthly_cap if r else 2}


@router.post("/pilots", status_code=201)
def create(body: PilotIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.maker_view(db, svc.create_pilot(db, p.user_id, body.model_dump()))


@router.get("/pilots/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(PMPilot).where(PMPilot.maker_id == p.user_id).order_by(PMPilot.created_at.desc())).scalars()
    return [svc.maker_view(db, x) for x in rows]


@router.get("/pilots/{pilot_id}")
def get_pilot(pilot_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.maker_view(db, svc.own_pilot(db, pilot_id, p.user_id))


@router.post("/pilots/{pilot_id}/open")
def open_(pilot_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    pilot = svc.own_pilot(db, pilot_id, p.user_id)
    svc.open_pilot(db, pilot)
    return svc.maker_view(db, pilot)


@router.post("/pilots/{pilot_id}/close")
def close(pilot_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    pilot = svc.own_pilot(db, pilot_id, p.user_id)
    pilot.status = "closed"
    return svc.maker_view(db, pilot)


@router.get("/pilots/{pilot_id}/verdicts")
def verdicts(pilot_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    pilot = svc.get_pilot(db, pilot_id)
    if pilot.status == "draft" and pilot.maker_id != p.user_id:
        raise NotFound("pilot not found")
    return svc.public_verdicts(db, pilot_id)


@router.get("/inbox")
def inbox(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.inbox(db, p.user_id)


@router.get("/invites/{invite_id}")
def get_invite(invite_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    inv, pilot = svc._invite_for_member(db, invite_id, p.user_id)
    return {"invite_id": inv.id, "status": inv.status, "pilot": svc.pilot_view(pilot), "agreement": inv.agreement}


@router.post("/invites/{invite_id}/accept")
def accept(invite_id: str, body: AcceptIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    inv = svc.accept(db, p.user_id, invite_id, body.accept_terms)
    return {"invite_id": inv.id, "status": inv.status, "agreement": inv.agreement, "escrow_deal_id": inv.escrow_deal_id}


@router.post("/invites/{invite_id}/decline")
def decline(invite_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"invite_id": invite_id, "status": svc.decline(db, p.user_id, invite_id).status}


@router.post("/invites/{invite_id}/checkins", status_code=201)
def add_checkin(invite_id: str, body: CheckinIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c = svc.checkin(db, p.user_id, invite_id, body.status, body.hours_spent, body.note)
    return {"id": c.id, "status": c.status}


@router.get("/invites/{invite_id}/checkins")
def list_checkins(invite_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    svc._invite_for_member(db, invite_id, p.user_id)
    rows = db.execute(select(PMCheckin).where(PMCheckin.invite_id == invite_id).order_by(PMCheckin.created_at)).scalars()
    return [{"status": c.status, "hours_spent": c.hours_spent, "note": c.note, "at": c.created_at} for c in rows]


@router.post("/invites/{invite_id}/feedback")
def feedback(invite_id: str, body: FeedbackIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.feedback_view(svc.submit_feedback(db, p.user_id, invite_id, body.model_dump()))


@router.get("/invites/{invite_id}/feedback")
def get_feedback(invite_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict | None:
    svc._invite_for_member(db, invite_id, p.user_id)
    fb = db.execute(select(PMFeedback).where(PMFeedback.invite_id == invite_id)).scalar_one_or_none()
    return svc.feedback_view(fb) if fb else None
