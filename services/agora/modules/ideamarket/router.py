"""Idea Market routes. Ideas, teasers, prior art and expert scores are always on; matching, signing and the
Deal Card need AGORA_FLAG_IDEAMARKET=1 (off by default until a lawyer has reviewed the Idea Agreement)."""
from __future__ import annotations

import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.modules.account.api import AdultHuman

from . import service, terms
from .models import Idea, IdeaMatch


def flag_on() -> bool:
    return os.environ.get("AGORA_FLAG_IDEAMARKET", "0") == "1"


def _enabled() -> None:
    if not flag_on():
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/ideamarket", tags=["ideamarket"])
Flag = Depends(_enabled)
Human = Annotated[Principal, Depends(require_human)]
Anyone = Annotated[Principal, Depends(get_principal)]
DB = Annotated[Session, Depends(get_db)]


class IdeaIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    teaser: str = Field(min_length=10, max_length=1000)
    full_text: str = Field(min_length=20, max_length=50_000)
    fields: list[str] = Field(default_factory=list, max_length=12)
    terms: dict[str, Any] | None = None


class ScoreIn(BaseModel):
    novelty: int = Field(ge=1, le=5)
    specificity: int = Field(ge=1, le=5)
    feasibility: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=1000)


class InterestIn(BaseModel):
    pitch: str = Field(min_length=1, max_length=4000)
    existing_work: str = Field(default="", max_length=20_000)  # accepted for compatibility, ignored (see /overlap)


class OverlapIn(BaseModel):
    existing_work: str = Field(min_length=1, max_length=20_000)  # used for the referee check only, not stored


class DealIn(BaseModel):
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="USD", max_length=8)


def card(db: Session, idea: Idea) -> dict:
    """Teaser card: safe for anyone signed in. Never contains the full text."""
    return {"id": idea.id, "title": idea.title, "teaser": idea.teaser, "fields": idea.fields or [],
            "scores": service.aggregate(db, idea.id), "prior_art": idea.prior_art, "status": idea.status,
            "terms": idea.terms, "owner_id": idea.owner_id, "seal_id": idea.seal_id, "sha256": idea.sha256,
            "created_at": idea.created_at.isoformat() if idea.created_at else None}


def detail(db: Session, idea: Idea, viewer_id: str) -> dict:
    full = service.read_full_text(db, idea, viewer_id)
    return {**card(db, idea), "full_text": full, "full_text_visible": full is not None, "notice": terms.NOTICE,
            "matching_enabled": flag_on()}


def match_out(db: Session, m: IdeaMatch, viewer_id: str) -> dict:
    idea = db.get(Idea, m.idea_id)
    agreement = terms.agreement_text(idea.title, idea.sha256, idea.seal_id, m.terms) if idea else ""
    return {"id": m.id, "status": m.status, "idea_id": m.idea_id, "idea": card(db, idea) if idea else None,
            "owner_id": m.owner_id, "builder_id": m.builder_id, "role": "owner" if viewer_id == m.owner_id else "builder",
            "pitch": m.pitch, "terms": m.terms, "agreement": agreement, "agreement_sha256": m.agreement_sha256,
            "overlap_check": m.overlap_check, "overlap": (m.overlap or {}).get("answers"),
            "owner_signed": m.owner_signed_at is not None, "builder_signed": m.builder_signed_at is not None,
            "can_read_full_text": m.status == "signed", "deal_id": m.deal_id,
            "created_at": m.created_at.isoformat() if m.created_at else None, "notice": terms.NOTICE}


@router.post("/ideas")
def create_idea(body: IdeaIn, p: AdultHuman, db: DB) -> dict:
    idea = service.create_idea(db, p.user_id, body.title, body.teaser, body.full_text, body.fields, body.terms)
    return detail(db, idea, p.user_id)


@router.get("/ideas")
def list_ideas(p: Anyone, db: DB, field: str | None = None, mine: bool = False) -> dict:
    return {"items": [card(db, i) for i in service.list_ideas(db, p.user_id, field, mine)], "notice": terms.NOTICE,
            "matching_enabled": flag_on()}


@router.get("/ideas/{idea_id}")
def get_idea(idea_id: str, p: Anyone, db: DB) -> dict:
    idea = service.get_idea(db, idea_id, p.user_id)
    if p.is_agent and idea.owner_id != p.user_id:  # agents never receive a revealed idea
        return {**card(db, idea), "full_text": None, "full_text_visible": False, "notice": terms.NOTICE,
                "matching_enabled": flag_on()}
    return detail(db, idea, p.user_id)


@router.post("/ideas/{idea_id}/withdraw")
def withdraw(idea_id: str, p: Human, db: DB) -> dict:
    return card(db, service.withdraw(db, idea_id, p.user_id))


@router.post("/ideas/{idea_id}/prior-art")
def prior_art(idea_id: str, p: Human, db: DB) -> dict:
    idea = service.run_prior_art(db, idea_id, p.user_id)
    return {"id": idea.id, **(idea.prior_art or {}),
            "notice": "An automated similarity hint, not a prior-art or patentability search. " + terms.NOTICE}


@router.post("/ideas/{idea_id}/scores")
def score(idea_id: str, body: ScoreIn, p: Human, db: DB) -> dict:
    idea = service.add_score(db, idea_id, p.user_id, body.novelty, body.specificity, body.feasibility, body.note)
    return {"id": idea.id, "scores": service.aggregate(db, idea.id)}


@router.post("/ideas/{idea_id}/interest", dependencies=[Flag])
def interest(idea_id: str, body: InterestIn, p: AdultHuman, db: DB) -> dict:
    return match_out(db, service.express_interest(db, idea_id, p.user_id, body.pitch, body.existing_work), p.user_id)


@router.get("/matches", dependencies=[Flag])
def matches(p: Anyone, db: DB, mine: bool = True) -> dict:
    return {"items": [match_out(db, m, p.user_id) for m in service.my_matches(db, p.user_id)]}


@router.get("/matches/{match_id}", dependencies=[Flag])
def get_match(match_id: str, p: Anyone, db: DB) -> dict:
    return match_out(db, service.get_match(db, match_id, p.user_id), p.user_id)


@router.post("/matches/{match_id}/accept", dependencies=[Flag])
def accept(match_id: str, p: AdultHuman, db: DB) -> dict:
    return match_out(db, service.respond(db, match_id, p.user_id, True), p.user_id)


@router.post("/matches/{match_id}/decline", dependencies=[Flag])
def decline(match_id: str, p: Human, db: DB) -> dict:
    return match_out(db, service.respond(db, match_id, p.user_id, False), p.user_id)


@router.post("/matches/{match_id}/overlap", dependencies=[Flag])
def overlap(match_id: str, body: OverlapIn, p: Human, db: DB) -> dict:
    """Forgetful Referee overlap check; allowed only once both sides have signed."""
    return match_out(db, service.run_overlap(db, match_id, p.user_id, body.existing_work), p.user_id)


@router.post("/matches/{match_id}/sign", dependencies=[Flag])
def sign(match_id: str, p: AdultHuman, db: DB) -> dict:
    return match_out(db, service.sign(db, match_id, p.user_id), p.user_id)


@router.post("/matches/{match_id}/deal", dependencies=[Flag])
def deal(match_id: str, p: AdultHuman, db: DB, body: DealIn | None = None) -> dict:
    if body is None:
        raise HTTPException(status_code=422, detail="amount_minor is required")
    m = service.create_deal(db, match_id, p.user_id, body.amount_minor, body.currency)
    return {**match_out(db, m, p.user_id), "deal_id": m.deal_id}
