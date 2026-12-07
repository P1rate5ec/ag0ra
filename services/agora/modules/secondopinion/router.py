"""Routes: "Get a second opinion" from anywhere, the helper inbox, claim/answer/accept, expert opt-in."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import BadRequest, NotFound
from agora.core.models import User
from agora.modules.account.api import require_member

from . import ladder, service, views
from .models import AuditEvent, Candidate, Escalation, Expert

router = APIRouter(prefix="/secondopinion", tags=["secondopinion"])


class EscalateIn(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    context_kind: str = Field(default="other", max_length=64)
    context_id: str | None = Field(default=None, max_length=128)
    group_id: str | None = None
    max_price_minor: int = Field(default=0, ge=0)
    deadline_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 14)
    confidential: bool = True
    exclude_institutions: list[str] = Field(default_factory=list, max_length=20)


class ClaimIn(BaseModel):
    agree_confidentiality: bool = False


class AnswerIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    references: list[str] = Field(default_factory=list, max_length=20)


class AcceptIn(BaseModel):
    accepted: bool
    reason: str = Field(default="", max_length=2000)


class HelpfulIn(BaseModel):
    helpful: bool
    note: str = Field(default="", max_length=1000)


class ReportIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200)
    details: str = Field(default="", max_length=2000)


class ExpertIn(BaseModel):
    fields: list[str] = Field(min_length=1, max_length=10)
    price_minor: int = Field(default=0, ge=0, le=100_000_00)
    currency: str = Field(default="USD", max_length=8)
    available: bool = True
    availability_note: str = Field(default="", max_length=300)
    institution: str = Field(default="", max_length=300)
    accepts_confidential: bool = True


def _visible(db: Session, escalation_id: str, user_id: str) -> tuple[Escalation, dict]:
    esc = db.get(Escalation, escalation_id)
    view = views.view_for(db, esc, user_id) if esc else None
    if esc is None or view is None:
        raise NotFound("escalation not found")
    return esc, view


@router.post("/escalations", status_code=201)
def escalate(body: EscalateIn, p: Principal = Depends(require_member), db: Session = Depends(get_db)) -> dict:
    """Humans escalate for themselves; an agent escalates on behalf of its owner (who stays answerable)."""
    requester, agent_id = p.user_id, None
    if p.is_agent:
        agent = db.get(User, p.user_id)
        if agent is None or not agent.owner_user_id:
            raise BadRequest("agent has no owner")
        requester, agent_id = agent.owner_user_id, p.user_id
    esc = service.escalate(db, requester, body.question, body.context_kind, body.context_id, agent_id=agent_id,
                           group_id=body.group_id, max_price_minor=body.max_price_minor,
                           deadline_minutes=body.deadline_minutes, confidential=body.confidential,
                           exclude_institutions=body.exclude_institutions)
    return views.status(db, esc)


@router.get("/escalations/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    col = Escalation.agent_id if p.is_agent else Escalation.requester_id
    rows = db.execute(select(Escalation).where(col == p.user_id).order_by(Escalation.created_at.desc()).limit(100)).scalars()
    return [views.status(db, service.advance(db, e)) for e in rows]


@router.get("/inbox")
def inbox(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    """Questions I was asked to help with (teasers until I claim)."""
    cands = db.execute(select(Candidate).where(Candidate.user_id == p.user_id).order_by(Candidate.created_at.desc()).limit(100)).scalars().all()
    out = []
    for c in cands:
        esc = db.get(Escalation, c.escalation_id)
        if esc is None:
            continue
        service.advance(db, esc)
        out.append(views.responder_view(db, esc) if esc.claimed_by == p.user_id else views.teaser_view(esc, c))
    return out


@router.get("/escalations/{escalation_id}")
def get_one(escalation_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    esc = db.get(Escalation, escalation_id)
    if esc is not None:
        service.advance(db, esc)
    return _visible(db, escalation_id, p.user_id)[1]


@router.post("/escalations/{escalation_id}/claim")
def claim(escalation_id: str, body: ClaimIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    _visible(db, escalation_id, p.user_id)
    esc = service.claim(db, escalation_id, p.user_id, body.agree_confidentiality)
    return views.responder_view(db, esc)


@router.post("/escalations/{escalation_id}/decline")
def decline(escalation_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    _visible(db, escalation_id, p.user_id)
    esc = service.decline(db, escalation_id, p.user_id)
    return {"id": esc.id, "declined": True}


@router.post("/escalations/{escalation_id}/answer")
def answer(escalation_id: str, body: AnswerIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    _visible(db, escalation_id, p.user_id)
    esc = service.answer(db, escalation_id, p.user_id, body.text, body.confidence, body.references)
    return views.responder_view(db, esc)


@router.post("/escalations/{escalation_id}/accept")
def accept(escalation_id: str, body: AcceptIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    esc = service.accept(db, escalation_id, p.user_id, body.accepted, body.reason)
    return views.status(db, esc)


@router.post("/escalations/{escalation_id}/helpful")
def helpful(escalation_id: str, body: HelpfulIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.mark_helpful(db, escalation_id, p.user_id, body.helpful, body.note)


@router.post("/escalations/{escalation_id}/approve-spend")
def approve_spend(escalation_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    """The human owner approves a payment their agent could not authorise from its allowance."""
    return views.status(db, service.approve_spend(db, escalation_id, p.user_id))


@router.post("/escalations/{escalation_id}/cancel")
def cancel(escalation_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return views.status(db, service.cancel(db, escalation_id, p.user_id))


@router.post("/escalations/{escalation_id}/report", status_code=201)
def report(escalation_id: str, body: ReportIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    """Abuse report by anyone who can see the escalation (requester, asked helper, claimer)."""
    esc, _ = _visible(db, escalation_id, p.user_id)
    try:
        from agora.modules.moderation import api as mod

        rid = mod.report(db, p.user_id, "other", f"secondopinion:{esc.id}", body.reason, body.details)
    except Exception:  # noqa: BLE001
        rid = None
    service.audit(db, esc, p.user_id, "reported", {"report_id": rid})
    return {"report_id": rid}


@router.get("/escalations/{escalation_id}/audit")
def audit_trail(escalation_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    esc, _ = _visible(db, escalation_id, p.user_id)
    if p.user_id not in (esc.requester_id, esc.agent_id, esc.claimed_by):
        raise NotFound("escalation not found")
    rows = db.execute(select(AuditEvent).where(AuditEvent.escalation_id == esc.id).order_by(AuditEvent.created_at)).scalars()
    return [{"action": r.action, "actor_is_you": r.actor_id == p.user_id, "details": r.details,
             "at": r.created_at.isoformat()} for r in rows]


def _expert_view(db: Session, ex: Expert) -> dict:
    return {"user_id": ex.user_id, "fields": ex.fields, "price_minor": ex.price_minor, "currency": ex.currency,
            "available": ex.available, "availability_note": ex.availability_note, "institution": ex.institution,
            "accepts_confidential": ex.accepts_confidential, "evidence": ex.evidence, "quality": ladder.quality(ex)}


@router.put("/expert")
def put_expert(body: ExpertIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    """Opt in (or update) as an outside expert. Evidence is recomputed from your imported works."""
    ex = db.execute(select(Expert).where(Expert.user_id == p.user_id)).scalar_one_or_none()
    if ex is None:
        ex = Expert(user_id=p.user_id)
        db.add(ex)
    fields = [f.strip()[:100] for f in body.fields if f.strip()]
    ex.fields, ex.price_minor, ex.currency = fields, body.price_minor, body.currency.upper()
    ex.available, ex.availability_note = body.available, body.availability_note
    ex.institution, ex.accepts_confidential = body.institution, body.accepts_confidential
    ex.evidence = ladder.compute_evidence(db, p.user_id, fields)
    db.flush()
    return _expert_view(db, ex)


@router.get("/expert")
def get_expert(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    ex = db.execute(select(Expert).where(Expert.user_id == p.user_id)).scalar_one_or_none()
    if ex is None:
        raise NotFound("not registered as an expert")
    return _expert_view(db, ex)


@router.delete("/expert", status_code=204)
def delete_expert(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    ex = db.execute(select(Expert).where(Expert.user_id == p.user_id)).scalar_one_or_none()
    if ex is not None:
        db.delete(ex)


@router.get("/experts/{user_id}")
def expert_credentials(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    """Public credentials of a registered expert (pen name, badges, paper evidence, quality). Blocked -> 404."""
    ex = db.execute(select(Expert).where(Expert.user_id == user_id)).scalar_one_or_none()
    if ex is None or user_id in ladder._blocked(db, p.user_id):
        raise NotFound("expert not found")
    return ladder.credentials(db, user_id)
