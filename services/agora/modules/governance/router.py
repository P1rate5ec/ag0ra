"""Governance routes: charters, votes, disputes. Humans only for anything that decides (require_human)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden
from agora.core.ids import utcnow

from . import disputes as dp
from . import service as sv
from .models import GovProposal

router = APIRouter(prefix="/governance", tags=["governance"])


class CharterIn(BaseModel):
    template: str = "standard"
    rules: dict[str, Any] | None = None


class ProposeIn(BaseModel):
    action: str
    payload: dict[str, Any] = {}
    title: str = Field(max_length=300)


class VoteIn(BaseModel):
    choice: str


class DisputeIn(BaseModel):
    subject_kind: str
    subject_id: str
    parties: list[str]
    statement: str = Field(max_length=5000)
    group_id: str | None = None
    money: bool = False


class VolunteerIn(BaseModel):
    note: str = ""
    active: bool = True


class NoteIn(BaseModel):
    note: str = Field(max_length=5000)


class ResolutionIn(BaseModel):
    resolution: str = Field(max_length=5000)


class RespondIn(BaseModel):
    accept: bool


@router.get("/charter-templates")
def templates(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    return {"templates": sv.CHARTER_TEMPLATES, "actions": sv.registered_actions(),
            "note": "Charters are the group's own rules, not legal documents."}


@router.get("/groups/{group_id}/charter")
def get_charter(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return sv.charter_dict(sv.current_charter(db, group_id), group_id)


@router.post("/groups/{group_id}/charter", status_code=201)
def adopt(group_id: str, body: CharterIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    c = sv.create_charter(db, group_id, p.user_id, body.template, body.rules)
    return sv.charter_dict(c, group_id)


@router.post("/groups/{group_id}/proposals", status_code=201)
def propose(group_id: str, body: ProposeIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return sv.proposal_dict(db, sv.propose(db, group_id, p.user_id, body.action, body.payload, body.title), p.user_id)


@router.get("/groups/{group_id}/proposals")
def list_proposals(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    sv.close_due_votes(db)
    rows = db.execute(select(GovProposal).where(GovProposal.group_id == group_id).order_by(GovProposal.created_at.desc())).scalars()
    return [sv.proposal_dict(db, x, p.user_id) for x in rows]


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    prop = sv.get_proposal(db, proposal_id)
    groups.require_member(db, prop.group_id, p.user_id)
    sv.close_due_votes(db)
    return sv.proposal_dict(db, prop, p.user_id)


@router.post("/proposals/{proposal_id}/vote", status_code=201)
def vote(proposal_id: str, body: VoteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    sv.close_due_votes(db)
    v = sv.cast_vote(db, proposal_id, p.user_id, body.choice)
    return {"proposal_id": proposal_id, "choice": v.choice}


@router.post("/admin/close-due")
def close_due(_: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    return {"closed": sv.close_due_votes(db, utcnow())}


@router.post("/disputes", status_code=201)
def open_dispute(body: DisputeIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    d = dp.open_dispute(db, p.user_id, body.subject_kind, body.subject_id, body.parties, body.statement, body.group_id, body.money)
    return dp.dispute_status(db, d.id, p.user_id)


@router.get("/disputes")
def my_disputes(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return dp.disputes_for(db, p.user_id)


@router.get("/disputes/{dispute_id}")
def dispute(dispute_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return dp.dispute_status(db, dispute_id, p.user_id)


@router.put("/mediators/me")
def volunteer(body: VolunteerIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    m = dp.volunteer(db, p.user_id, body.note, body.active)
    return {"user_id": m.user_id, "active": m.active}


@router.get("/mediation")
def my_mediations(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [x for x in dp.disputes_for(db, p.user_id) if x.get("mediator_id") == p.user_id]


@router.post("/disputes/{dispute_id}/notes", status_code=201)
def add_note(dispute_id: str, body: NoteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    dp.add_note(db, dispute_id, p.user_id, body.note)
    return {"ok": True}


@router.get("/disputes/{dispute_id}/notes")
def get_notes(dispute_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return dp.notes(db, dispute_id, p.user_id)


@router.post("/disputes/{dispute_id}/resolution")
def propose_resolution(dispute_id: str, body: ResolutionIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    dp.propose_resolution(db, dispute_id, p.user_id, body.resolution)
    return dp.dispute_status(db, dispute_id, p.user_id)


@router.post("/disputes/{dispute_id}/respond")
def respond(dispute_id: str, body: RespondIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    if p.user_id is None:
        raise Forbidden()
    dp.respond(db, dispute_id, p.user_id, body.accept)
    return dp.dispute_status(db, dispute_id, p.user_id)
