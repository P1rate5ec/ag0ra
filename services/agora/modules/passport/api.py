"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import allowance, service, signing


def record_test(db: Session, agent_id: str, test_kind: str, name: str, result: str, evidence_ref: str = "", agent_version: str = "") -> str:
    """Record a test result on an agent's passport (House Exam, Signed Skills, ...). Returns the record id."""
    return service.record_test(db, agent_id, test_kind, name, result, evidence_ref, agent_version)


def authorize_spend(db: Session, agent_id: str, amount_minor: int, purpose: str, counterparty_id: str | None,
                    approval_id: str | None = None) -> dict[str, Any]:
    """{"allowed": bool, "reason": str, "needs_human": bool, ...}. Reserves the amount when allowed. No money moves here."""
    return allowance.authorize_spend(db, agent_id, amount_minor, purpose, counterparty_id, approval_id)


def release_spend(db: Session, spend_id: str) -> bool:
    return allowance.release_spend(db, spend_id)


def get_passport(db: Session, agent_id: str) -> dict[str, Any]:
    """The signed passport document (raises 404 if the agent does not exist)."""
    return service.build_passport(db, agent_id)


def verify_passport(doc: dict[str, Any]) -> bool:
    return signing.verify(doc)


def get_terms(db: Session, kind: str, subject_id: str) -> dict[str, Any] | None:
    """Published standing terms of a user (kind="user") or group (kind="group"), or None."""
    return service.get_terms(db, kind, subject_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    from sqlalchemy import select

    from .models import Allowance, StandingTerms

    al = db.execute(select(Allowance).where(Allowance.owner_id == user_id)).scalars().all()
    tm = db.execute(select(StandingTerms).where(StandingTerms.published_by == user_id)).scalars().all()
    return {"allowances": [{"agent_id": a.agent_id, "per_tx_minor": a.per_tx_minor, "per_day_minor": a.per_day_minor,
                            "per_month_minor": a.per_month_minor, "purposes": a.purposes, "counterparties": a.counterparties} for a in al],
            "standing_terms": [{"kind": t.subject_kind, "subject_id": t.subject_id, "offers": t.offers, "enabled": t.enabled} for t in tm]}
