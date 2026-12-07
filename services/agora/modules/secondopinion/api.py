"""Second Opinion: the one escalation primitive every module (and BYO agents via MCP) calls when stuck.

Import lazily inside your function and degrade gracefully:

    try:
        from agora.modules.secondopinion import api as so
        esc = so.escalate(db, owner_id, question, "paperroom", room_id, agent_id=agent_id)
    except Exception:
        esc = None

Answers come back as `status(...)["answer"]`, labelled `kind="human_expert_input"`, `trusted_for_prompt=False`:
never put the text in an LLM system prompt.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service, views
from .models import Answer, AuditEvent, Candidate, Escalation, Expert


def escalate(db: Session, requester_id: str, question: str, context_kind: str, context_id: str | None,
             agent_id: str | None = None, group_id: str | None = None, max_price_minor: int = 0,
             deadline_minutes: int | None = None, confidential: bool = True) -> dict[str, Any]:
    """Open an escalation. requester_id is the HUMAN who answers for it (an agent's owner); agent_id the stuck agent.

    Step 1 asks the most relevant members of `group_id` (or all the requester's groups); on time-out step 2 asks
    verified outside experts. A price above 0 needs AGORA_FLAG_SECONDOPINION_PAID=1 (otherwise only free answers).
    Raises HTTPException subclasses (400/403/409) on bad input, rate limit or ownership failure.
    """
    esc = service.escalate(db, requester_id, question, context_kind, context_id, agent_id=agent_id, group_id=group_id,
                           max_price_minor=max_price_minor, deadline_minutes=deadline_minutes, confidential=confidential)
    return views.status(db, esc)


def status(db: Session, escalation_id: str) -> dict[str, Any]:
    """Current state (time-outs applied). Keys: id, state, payment_state, answer (structured or None), ...

    No permission check: callers must only pass escalations their user/agent owns.
    state: team | experts | claimed | answered | accepted | rejected | expired | cancelled.
    """
    esc = service.get(db, escalation_id)
    service.advance(db, esc)
    return views.status(db, esc)


def answer(db: Session, escalation_id: str, responder_id: str, text: str, confidence: float | None = None,
           references: list[str] | None = None) -> dict[str, Any]:
    """The claimer answers. Returns the status as the requester sees it."""
    esc = service.answer(db, escalation_id, responder_id, text, confidence=confidence, references=references)
    return views.status(db, esc)


def accept(db: Session, escalation_id: str, requester_id: str, accepted: bool, reason: str = "") -> dict[str, Any]:
    """The requester accepts (releases payment) or rejects (dispute path via escrow) the answer."""
    esc = service.accept(db, escalation_id, requester_id, accepted, reason)
    return views.status(db, esc)


def claim(db: Session, escalation_id: str, user_id: str, agree_confidentiality: bool = False) -> dict[str, Any]:
    esc = service.claim(db, escalation_id, user_id, agree_confidentiality)
    return views.responder_view(db, esc)


def mark_helpful(db: Session, escalation_id: str, requester_id: str, helpful: bool, note: str = "") -> dict[str, Any]:
    """Rate the answer; helpful=True gives the responder an assist (assists.api.give when that module exists)."""
    return service.mark_helpful(db, escalation_id, requester_id, helpful, note)


def advance_due(db: Session, now: datetime | None = None) -> int:
    """Periodic worker hook: team -> experts -> expired, claim no-shows, auto-accept after the review window."""
    return service.advance_due(db, now)


def escalations_for_context(db: Session, context_kind: str, context_id: str) -> list[dict[str, Any]]:
    """Escalations opened from one place (a paper room, a group thread, ...). No permission check."""
    rows = db.execute(select(Escalation).where(Escalation.context_kind == context_kind, Escalation.context_id == context_id)
                      .order_by(Escalation.created_at.desc())).scalars().all()
    return [views.status(db, e) for e in rows]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    mine = db.execute(select(Escalation).where(Escalation.requester_id == user_id)).scalars().all()
    answers = db.execute(select(Answer).where(Answer.responder_id == user_id)).scalars().all()
    expert = db.execute(select(Expert).where(Expert.user_id == user_id)).scalar_one_or_none()
    asked = db.execute(select(Candidate).where(Candidate.user_id == user_id)).scalars().all()
    return {
        "escalations": [views.status(db, e) for e in mine],
        "answers_given": [{"escalation_id": a.escalation_id, "text": a.text, "confidence": a.confidence,
                           "references": a.references, "at": a.created_at.isoformat() if a.created_at else None} for a in answers],
        "asked_to_help": [{"escalation_id": c.escalation_id, "step": c.step, "status": c.status} for c in asked],
        "expert_profile": None if expert is None else {
            "fields": expert.fields, "price_minor": expert.price_minor, "currency": expert.currency,
            "available": expert.available, "institution": expert.institution, "evidence": expert.evidence},
    }


def delete_user_data(db: Session, user_id: str) -> None:
    """user.deleted: redact their questions and answers (keep audit shape for counterparties), drop expert profile."""
    for e in db.execute(select(Escalation).where(Escalation.requester_id == user_id)).scalars():
        e.question, e.teaser, e.decision_reason = "[deleted]", "[deleted]", ""
        if e.state in ("team", "experts", "claimed"):
            e.state, e.step_deadline = "cancelled", None
    for a in db.execute(select(Answer).where(Answer.responder_id == user_id)).scalars():
        a.text, a.references = "[deleted]", []
    for row in db.execute(select(Expert).where(Expert.user_id == user_id)).scalars():
        db.delete(row)
    for c in db.execute(select(Candidate).where(Candidate.user_id == user_id, Candidate.status == "notified")).scalars():
        c.status = "closed"
    for ev in db.execute(select(AuditEvent).where(AuditEvent.actor_id == user_id)).scalars():
        ev.actor_id = None
    db.flush()


# Picked up by agora.worker: time-outs, no-shows and auto-accept.
PERIODIC_JOBS = [("secondopinion.advance_due", advance_due, 60)]
