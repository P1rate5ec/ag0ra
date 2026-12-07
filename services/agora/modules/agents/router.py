"""HTTP routes for AI agents, mounted at /v1/agents."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.auth import Principal, get_principal, require_admin, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.modules.staffaudit import api as staffaudit

from . import assistant, personal, rooms
from . import runtime as rt
from .models import Approval, AuditLog, Prescreen, Room

router = APIRouter(prefix="/agents", tags=["agents"])


class SettingsIn(BaseModel):
    ai_opt_in: bool | None = None
    allow_prescreen: bool | None = None
    allow_rooms: bool | None = None
    shareable_fields: list[str] | None = None
    tiers: dict[str, Literal["fast", "standard", "deep"]] | None = None


def _settings_out(s) -> dict:
    return {"ai_opt_in": s.ai_opt_in, "allow_prescreen": s.allow_prescreen, "allow_rooms": s.allow_rooms,
            "shareable_fields": s.shareable_fields or [], "tiers": s.tiers or {}}


@router.get("/settings")
def get_settings(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _settings_out(rt.get_settings_row(db, p.user_id))


@router.put("/settings")
def put_settings(body: SettingsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    s = rt.get_settings_row(db, p.user_id)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.flush()
    rt.audit(db, None, "settings.updated", actor_id=p.user_id, owner_id=p.user_id, detail={"fields": list(body.model_dump(exclude_none=True))})
    return _settings_out(s)


@router.get("/usage")
def my_usage(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {"budget": rt.budget_for(db, "owner", p.user_id), "used": rt.usage_totals(db, "owner", p.user_id)}


class BudgetIn(BaseModel):
    daily_tokens: int | None = Field(default=None, ge=0)
    monthly_tokens: int | None = Field(default=None, ge=0)
    daily_usd: float | None = Field(default=None, ge=0)
    monthly_usd: float | None = Field(default=None, ge=0)


@router.put("/budgets/{scope_type}/{scope_id}")
def put_budget(scope_type: Literal["owner", "group", "system"], scope_id: str, body: BudgetIn, p: Principal = Depends(require_admin),
               db: Session = Depends(get_db)):
    staffaudit.record(db, p, "agents.set_budget", [scope_id] if scope_type == "owner" else [], (f"budget_{scope_type}", scope_id))
    return rt.set_budget(db, scope_type, scope_id, **body.model_dump())


@router.get("/audit")
def my_audit(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog).where((AuditLog.owner_id == p.user_id) | (AuditLog.actor_id == p.user_id))
                      .order_by(AuditLog.created_at.desc()).limit(200)).scalars().all()
    return [{"action": r.action, "agent_id": r.agent_id, "group_id": r.group_id, "detail": r.detail,
             "at": r.created_at.isoformat() if r.created_at else None} for r in rows]


# ---------- group assistant ----------

class AssistantIn(BaseModel):
    enabled: bool = True


@router.post("/groups/{group_id}/assistant")
def set_assistant(group_id: str, body: AssistantIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return assistant.set_assistant(db, group_id, p.user_id, body.enabled)


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    topic: str | None = None
    post: bool = False


@router.post("/groups/{group_id}/ask")
def ask(group_id: str, body: AskIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    core_groups.require_member(db, group_id, p.user_id)
    group = core_groups.get_group(db, group_id)
    answer = assistant.run_command(db, group_id, body.text, p.user_id, body.topic)
    delivered = "response"
    if body.post:
        agent = assistant.get_assistant(db, group_id)
        if agent is not None:
            delivered = assistant.deliver(db, group, agent, p.user_id, body.topic, answer)
    return {"answer": answer, "label": rt.AI_LABEL, "delivered": delivered}


# ---------- personal agent ----------

class PersonalIn(BaseModel):
    name: str | None = Field(default=None, max_length=100)


def _agent_out(a) -> dict:
    return {"id": a.id, "user_id": a.user_id, "kind": a.kind, "name": a.name, "enabled": a.enabled}


@router.post("/personal")
def create_personal(body: PersonalIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _agent_out(personal.create_personal(db, p.user_id, body.name))


@router.get("/personal")
def get_personal(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    a = personal.get_personal(db, p.user_id)
    if a is None:
        raise NotFound("you have no personal agent yet")
    return _agent_out(a)


class BriefIn(BaseModel):
    period: Literal["daily", "weekly"] = "weekly"


@router.post("/personal/brief")
def brief(body: BriefIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return {"brief": personal.brief(db, p.user_id, body.period), "label": rt.AI_LABEL}


class DraftIn(BaseModel):
    kind: Literal["post", "intro_note"]
    instructions: str = Field(default="", max_length=4000)
    group_id: str | None = None
    topic: str | None = None
    target_user_id: str | None = None


def _approval_out(a: Approval) -> dict:
    return {"id": a.id, "action": a.action, "status": a.status, "payload": a.payload, "agent_id": a.agent_id,
            "created_at": a.created_at.isoformat() if a.created_at else None}


@router.post("/personal/drafts")
def draft(body: DraftIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _approval_out(personal.draft(db, p.user_id, body.kind, body.instructions, body.group_id, body.target_user_id, body.topic))


@router.get("/personal/suggestions")
def suggestions(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return personal.suggest_people(db, p.user_id)


@router.get("/approvals")
def approvals(status: str | None = "pending", p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return [_approval_out(a) for a in personal.list_approvals(db, p.user_id, status or None)]


class DecideIn(BaseModel):
    text: str | None = Field(default=None, max_length=8000)


@router.post("/approvals/{approval_id}/approve")
def approve(approval_id: str, body: DecideIn | None = None, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return _approval_out(personal.decide(db, p.user_id, approval_id, True, body.text if body else None))


@router.post("/approvals/{approval_id}/reject")
def reject(approval_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _approval_out(personal.decide(db, p.user_id, approval_id, False))


# ---------- pre-screening ----------

class PrescreenIn(BaseModel):
    other_user_id: str
    turns: int = Field(default=personal.MAX_PRESCREEN_TURNS, ge=2, le=personal.MAX_PRESCREEN_TURNS)


@router.post("/prescreen")
def prescreen(body: PrescreenIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ps = personal.prescreen(db, p.user_id, body.other_user_id, body.turns)
    return personal.prescreen_view(ps, p.user_id)


@router.get("/prescreen/{prescreen_id}")
def get_prescreen(prescreen_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ps = db.get(Prescreen, prescreen_id)
    if ps is None:
        raise NotFound("not found")
    return personal.prescreen_view(ps, p.user_id)


# ---------- AI study rooms ----------

class RoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=4000)
    agent_ids: list[str] = Field(min_length=2, max_length=rooms.MAX_AGENTS)
    max_rounds: int = Field(default=3, ge=1, le=rooms.MAX_ROUNDS)


def _room_out(r: Room) -> dict:
    return {"group_id": r.group_id, "question": r.question, "agent_ids": r.agent_ids, "rounds_done": r.rounds_done,
            "max_rounds": r.max_rounds, "status": r.status, "summary": r.summary}


@router.post("/rooms")
def create_room(body: RoomIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _room_out(rooms.create_room(db, p.user_id, body.name, body.question, body.agent_ids, body.max_rounds))


class RunIn(BaseModel):
    rounds: int = Field(default=1, ge=1, le=rooms.MAX_ROUNDS)


@router.post("/rooms/{group_id}/run")
def run_room(group_id: str, body: RunIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return _room_out(rooms.run_rounds(db, group_id, p.user_id, body.rounds))


@router.get("/rooms/{group_id}")
def get_room(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return _room_out(rooms.get_room(db, group_id, p.user_id))
