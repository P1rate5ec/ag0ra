"""Serialisation: full status for callers, viewer-filtered views for routes."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ladder, payment
from .models import Answer, Candidate, Escalation
from .service import ANSWER_NOTICE


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def structured_answer(db: Session, esc: Escalation, reveal: bool = True) -> dict[str, Any] | None:
    ans = db.execute(select(Answer).where(Answer.escalation_id == esc.id).order_by(Answer.created_at.desc())).scalars().first()
    if ans is None:
        return None
    out: dict[str, Any] = {
        "kind": "human_expert_input", "trusted_for_prompt": False, "notice": ANSWER_NOTICE,
        "step": esc.claimed_step, "confidence": ans.confidence, "references": list(ans.references or []),
        "responder": ladder.credentials(db, ans.responder_id, esc.question), "answered_at": _iso(ans.created_at),
        "text": None, "withheld": None,
    }
    if reveal:
        out["text"] = ans.text
    else:
        out["withheld"] = "fund the deal to read the answer (paid on acceptance; Agora does not hold the funds)"
    return out


def status(db: Session, esc: Escalation) -> dict[str, Any]:
    """Full status for the requester or the calling module (no permission check here)."""
    reveal = esc.price_minor <= 0 or payment.is_funded(db, esc.deal_id)
    n_cand = len(db.execute(select(Candidate.id).where(Candidate.escalation_id == esc.id)).all())
    return {
        "id": esc.id, "state": esc.state, "requester_id": esc.requester_id, "agent_id": esc.agent_id,
        "group_id": esc.group_id, "context_kind": esc.context_kind, "context_id": esc.context_id,
        "question": esc.question, "confidential": esc.confidential, "max_price_minor": esc.max_price_minor,
        "price_minor": esc.price_minor, "currency": esc.currency, "payment_state": esc.payment_state,
        "payment": payment.release_steps(db, esc) if esc.deal_id else None,
        "deadline_at": _iso(esc.deadline_at), "step_deadline": _iso(esc.step_deadline), "candidates_asked": n_cand,
        "claimed_step": esc.claimed_step, "claimed": esc.claimed_by is not None, "review_until": _iso(esc.review_until),
        "accepted": esc.accepted, "accepted_by": esc.accepted_by, "helpful": esc.helpful,
        "answer": structured_answer(db, esc, reveal=reveal), "created_at": _iso(esc.created_at),
        "not_advice": "Peer expert input, not professional, medical or legal advice.",
    }


def teaser_view(esc: Escalation, cand: Candidate) -> dict[str, Any]:
    """What an asked teammate/expert sees before claiming."""
    return {"id": esc.id, "state": esc.state, "step": cand.step, "your_status": cand.status,
            "teaser": esc.teaser, "confidential": esc.confidential,
            "question": None if esc.confidential else esc.question, "context_kind": esc.context_kind,
            "price_minor": (cand.why or {}).get("price_minor", 0), "step_deadline": _iso(esc.step_deadline),
            "requires_confidentiality": esc.confidential}


def responder_view(db: Session, esc: Escalation) -> dict[str, Any]:
    """What the claimer sees: the full question (after agreeing to confidentiality), not the payment internals."""
    return {"id": esc.id, "state": esc.state, "question": esc.question, "context_kind": esc.context_kind,
            "confidential": esc.confidential, "confidentiality_agreed": esc.confidentiality_agreed,
            "price_minor": esc.price_minor, "currency": esc.currency, "payment_state": esc.payment_state,
            "step_deadline": _iso(esc.step_deadline), "accepted": esc.accepted,
            "answer": structured_answer(db, esc, reveal=True)}


def view_for(db: Session, esc: Escalation, viewer_id: str) -> dict[str, Any] | None:
    from agora.core.models import User

    if viewer_id == esc.requester_id or viewer_id == esc.agent_id:
        return status(db, esc)
    viewer = db.get(User, viewer_id)
    if viewer is not None and viewer.is_agent and viewer.owner_user_id == esc.requester_id:
        return status(db, esc)
    if viewer_id == esc.claimed_by:
        return responder_view(db, esc)
    cand = db.execute(select(Candidate).where(Candidate.escalation_id == esc.id, Candidate.user_id == viewer_id)
                      .order_by(Candidate.created_at.desc())).scalars().first()
    if cand is not None:
        return teaser_view(esc, cand)
    return None
