from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, get_principal_allow_banned, require_moderator
from agora.core.db import get_db
from agora.modules.staffaudit import api as staffaudit

from . import safety_routes, service, staff_actions
from .models import Appeal, AuditLog, Report

router = APIRouter(prefix="/moderation", tags=["moderation"])

POLICY = {
    "minimum_age": 13,  # stated only in the policy, Terms and Privacy, never advertised (the founder 2026-12-06)
    "summary": [
        "Agora is for people doing research and study together.",
        "Be respectful: no harassment, hate, threats, sexual content involving minors, or impersonation.",
        "No spam, scams, repeated links, or harvesting of other people's contact details.",
        "AI agents are always labelled and act only with a human's approval.",
        "You can block anyone and report any user, message, post, profile, group or agent from its menu.",
        "Moderators review reports; actions can be appealed once per action.",
    ],
    "contact_email": "safety@agora.example",  # placeholder: replace before launch (see docs/NEEDS_HUMAN.md)
    "report_response": "Reports are reviewed by people; urgent threats to safety should go to local emergency services.",
}


class ReportIn(BaseModel):
    kind: Literal["user", "chat_message", "feed_status", "profile", "group", "agent", "other"]
    target_id: str = Field(min_length=1, max_length=128)
    reason: Literal["spam", "harassment", "hate", "sexual", "violence", "self_harm", "impersonation", "scam", "minor", "other"]
    details: str = Field(default="", max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=10)
    target_user_id: str | None = Field(default=None, max_length=64)


class ResolveIn(BaseModel):
    action: Literal["dismiss", "warn", "remove_content", "suspend", "ban"]
    note: str = Field(default="", max_length=2000)
    # Only for a report the server could not bind to an account (chat message, group, other): the moderator names the
    # author after checking the content. Recorded as target_set_by; refused when the report already has a target.
    target_user_id: str | None = Field(default=None, max_length=64)


class AppealIn(BaseModel):
    text: str = Field(default="", max_length=4000)


class DecideIn(BaseModel):
    overturn: bool
    note: str = Field(default="", max_length=2000)


def _rep(r: Report, staff: bool = True) -> dict:
    out = {"id": r.id, "kind": r.target_kind, "target_id": r.target_id, "reason": r.reason, "status": r.status,
           "created_at": r.created_at, "resolution": r.resolution}
    if staff:
        out.update(reporter_id=r.reporter_id, source=r.source, target_user_id=r.target_user_id, details=r.details,
                   claimed_user_id=r.claimed_user_id, target_set_by=r.target_set_by, proposed_action=r.proposed_action,
                   proposed_by=r.proposed_by,
                   evidence_ids=r.evidence_ids, assigned_to=r.assigned_to, resolution_note=r.resolution_note, resolved_by=r.resolved_by)
    return out


def _appeal(a: Appeal) -> dict:
    return {"id": a.id, "action_id": a.action_id, "user_id": a.user_id, "text": a.text, "status": a.status, "decision_note": a.decision_note}


@router.get("/policy")
def policy() -> dict:
    return POLICY


@router.post("/blocks/{user_id}", status_code=201)
def block(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    if not service.allow_action(db, p.user_id, "block", 100, 3600):
        raise HTTPException(429, "too many blocks, try again later")
    row = service.block(db, p.user_id, user_id)
    return {"blocked_id": row.blocked_id, "created_at": row.created_at}


@router.delete("/blocks/{user_id}")
def unblock(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return {"removed": service.unblock(db, p.user_id, user_id)}


@router.get("/blocks")
def list_blocks(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = service.blocks_by(db, p.user_id)
    names = safety_routes._names(db, [b.blocked_id for b in rows])
    return [{"blocked_id": b.blocked_id, "display_name": names.get(b.blocked_id, "Member"), "created_at": b.created_at} for b in rows]


@router.post("/reports", status_code=201)
def create_report(body: ReportIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    if not service.allow_action(db, p.user_id, "report", 20, 3600):
        raise HTTPException(429, "too many reports, try again later")
    rep = service.create_report(db, p.user_id, body.kind, body.target_id, body.reason, body.details, body.evidence_ids, body.target_user_id)
    return _rep(rep, staff=False)


@router.get("/queue")
def get_queue(status: str | None = "open", limit: int = 50, offset: int = 0,
              p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    return staffaudit.audited(db, p, "moderation.queue_view", [_rep(r) for r in service.queue(db, status, limit, offset)],
                              ("moderation_queue", status or "all"))


@router.post("/queue/{report_id}/assign")
def assign(report_id: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "moderation.assign", _rep(service.assign(db, report_id, p.user_id)), ("report", report_id))


@router.post("/queue/{report_id}/resolve")
def resolve(report_id: str, body: ResolveIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "moderation.resolve", _rep(service.resolve(db, report_id, p.user_id, body.action, body.note, p.is_admin,
                                                                       body.target_user_id)),
                              ("report", report_id))


@router.get("/audit")
def audit(limit: int = 100, offset: int = 0, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    def row(a: AuditLog) -> dict:
        return {"id": a.id, "actor_id": a.actor_id, "action": a.action, "subject_type": a.subject_type,
                "subject_id": a.subject_id, "detail": a.detail, "created_at": a.created_at}
    return staffaudit.audited(db, p, "moderation.audit_view", [row(a) for a in service.audit_log(db, limit, offset)],
                              ("moderation_audit", None))


@router.post("/users/{user_id}/unban")
def unban(user_id: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    """Two staff members (staff_actions.py): the first call proposes, a different staff member's call lifts it."""
    out = staff_actions.act(db, p.user_id, p.is_admin, user_id, "unban")
    if out["state"] == "proposed":
        staffaudit.record(db, p, "moderation.unban_proposed", [user_id], ("user", user_id))
        return {"user_id": user_id, "status": "awaiting_second", "report_id": out["report_id"]}
    staffaudit.record(db, p, "moderation.unban", [user_id], ("user", user_id))
    return {"user_id": user_id, "status": "active", "report_id": out["report_id"]}


@router.get("/me/actions")
def my_actions(p: Principal = Depends(get_principal_allow_banned), db: Session = Depends(get_db)) -> list[dict]:
    # keeps the original keys; adds reason_category, content {kind, target_id} | None, appeal {id, status, decision_note} | None
    return [safety_routes.action_detail(db, a) for a in service.actions_for(db, p.user_id)]


@router.post("/actions/{action_id}/appeal", status_code=201)
def appeal(action_id: str, body: AppealIn, p: Principal = Depends(get_principal_allow_banned), db: Session = Depends(get_db)) -> dict:
    return _appeal(service.file_appeal(db, p.user_id, action_id, body.text))


@router.get("/appeals")
def appeals(p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    return staffaudit.audited(db, p, "moderation.appeals_view", [_appeal(a) for a in service.open_appeals(db)], ("appeals", None))


@router.post("/appeals/{appeal_id}/decide")
def decide(appeal_id: str, body: DecideIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "moderation.appeal_decide",
                              _appeal(service.decide_appeal(db, appeal_id, p.user_id, body.overturn, body.note)), ("appeal", appeal_id))


router.include_router(safety_routes.router)  # mutes, restricts, muted words, contact prefs, my reports
