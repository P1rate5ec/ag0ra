"""Functions other modules may call. Import lazily: `from agora.modules.agents import api as agents_api`."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import assistant
from . import runtime as rt
from .models import Agent, AgentMemory, AgentSettings, Approval, AuditLog, Prescreen, Usage


def ai_visible_messages(db: Session, group, msgs: list[dict]) -> list[dict]:
    """The chat messages AI may see in `group` (audit N9): posted after the group allowed AI, by senders who agreed.
    Every AI reader of group chat (built-in or connected outside AI) must pass messages through this."""
    from .consent import ai_visible

    return ai_visible(db, group, msgs)


def group_assistant_summarize(db: Session, group_id: str, topic: str | None = None) -> str:
    """Summary of a group's chat (optionally one topic) by its assistant. Raises 404 if the assistant is off."""
    return assistant.summarize(db, group_id, topic)


def ask_llm(db: Session | None, owner_id: str | None, purpose: str, system: str, messages: list[dict[str, str]],
            tier: str = "standard", group_id: str | None = None, max_tokens: int = 1024,
            confidential: bool = False, standing_rules: bool = True) -> str:
    """Budget-checked, rate-limited, audited LLM gateway for every module.

    `system` must be your own fixed instructions; put any user/agent/web/paper text in `messages`
    (wrap it with `wrap_untrusted`). The standing safety rules are prepended to `system` for you.
    With neither `owner_id` nor `group_id` the call is charged to the system budget. `confidential=True` marks
    sealed or unpublished member material: refused unless the provider is confirmed zero-retention.
    Raises HTTP 429 when a budget or rate limit is exhausted, 503 when the operator paused agents.
    `db=None` is only for callers handed no session (see `gateway.complete`). `standing_rules=False` skips the
    agent rules (for plain model answers that are not an agent speaking, e.g. Field Verdict benchmark answers).
    """
    return rt.call_llm(db, purpose=purpose, system=rt.system_prompt(system) if standing_rules else system, messages=messages, tier=tier,
                       owner_id=owner_id, group_id=group_id, actor_id=owner_id, max_tokens=max_tokens,
                       confidential=confidential)


def wrap_untrusted(label: str, text: str) -> str:
    """Wrap untrusted text for a `messages` entry."""
    return rt.untrusted(label, text)


def ai_opted_in(db: Session, user_id: str) -> bool:
    """True when the user turned on AI features for their private content (off by default)."""
    return rt.has_opted_in(db, user_id)


def export_user_data(db: Session, user_id: str) -> dict:
    s = db.execute(select(AgentSettings).where(AgentSettings.user_id == user_id)).scalar_one_or_none()
    agents = list(db.execute(select(Agent).where(Agent.owner_user_id == user_id)).scalars().all())
    agent_ids = [a.id for a in agents]
    mem = list(db.execute(select(AgentMemory).where(AgentMemory.agent_id.in_(agent_ids))).scalars().all()) if agent_ids else []
    appr = db.execute(select(Approval).where(Approval.owner_id == user_id)).scalars().all()
    ps = db.execute(select(Prescreen).where((Prescreen.user_a == user_id) | (Prescreen.user_b == user_id))).scalars().all()
    usage = db.execute(select(Usage).where(Usage.owner_id == user_id)).scalars().all()
    audit = db.execute(select(AuditLog).where((AuditLog.owner_id == user_id) | (AuditLog.actor_id == user_id))).scalars().all()
    return {
        "settings": {"ai_opt_in": s.ai_opt_in, "allow_prescreen": s.allow_prescreen, "allow_rooms": s.allow_rooms,
                     "shareable_fields": s.shareable_fields, "tiers": s.tiers} if s else None,
        "agents": [{"id": a.id, "kind": a.kind, "name": a.name, "enabled": a.enabled} for a in agents],
        "memory": [{"agent_id": m.agent_id, "scope": m.scope, "summary": m.summary, "recent": m.recent} for m in mem],
        "approvals": [{"id": a.id, "action": a.action, "status": a.status, "payload": a.payload} for a in appr],
        "prescreens": [{"id": p.id, "with": p.user_b if p.user_a == user_id else p.user_a,
                        "report": p.report_a if p.user_a == user_id else p.report_b} for p in ps],
        "usage": [{"purpose": u.purpose, "model": u.model, "tokens": u.input_tokens + u.output_tokens,
                   "cost_usd": u.cost_usd, "at": u.created_at.isoformat() if u.created_at else None} for u in usage],
        "audit": [{"action": a.action, "agent_id": a.agent_id, "at": a.created_at.isoformat() if a.created_at else None}
                  for a in audit],
    }
