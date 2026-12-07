"""Plans for AI access. Individuals use AI access free, with fair-use limits. A business plan (priced elsewhere) raises
the limits and is metered: every call is already in `byoagent_audit`, and `usage_summary` turns that into numbers.

Which plan an owner is on comes from a module that does not exist yet (business accounts are being designed in
another thread). We look for `agora.modules.business.api.plan_of(db, user_id) -> str` and fall back to "individual".
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.ids import utcnow

from .models import ByoAudit

# Per agent: calls per minute. Per owner (all their agents): calls per day. Per agent: posts per hour, drafts per day.
PLANS: dict[str, dict] = {
    "individual": {"label": "Free", "agent_per_minute": 30, "owner_per_day": 2000, "posts_per_hour": 5, "drafts_per_day": 10,
                   "max_agents": 10, "metered": False},
    "business": {"label": "Business", "agent_per_minute": 120, "owner_per_day": 50_000, "posts_per_hour": 20,
                 "drafts_per_day": 100, "max_agents": 100, "metered": True},
}
DEFAULT_PLAN = "individual"


def plan_for(db: Session, owner_id: str) -> str:
    try:
        from agora.modules.business import api as business  # type: ignore[import-not-found]

        plan = business.plan_of(db, owner_id)
    except (ImportError, AttributeError):
        return DEFAULT_PLAN
    return plan if plan in PLANS else DEFAULT_PLAN


def limits_for(db: Session, owner_id: str) -> dict:
    return PLANS[plan_for(db, owner_id)]


def usage_summary(db: Session, owner_id: str, start: datetime | None = None, end: datetime | None = None) -> dict:
    """Calls made by all of an owner's agents in [start, end): total and per tool. Default window: last 30 days.
    Metadata only (tool names and counts), never content. For billing a business plan and for the member's own view."""
    end = end or utcnow()
    start = start or end - timedelta(days=30)
    rows = db.execute(select(ByoAudit.action, func.count(ByoAudit.id))
                      .where(ByoAudit.owner_id == owner_id, ByoAudit.created_at >= start, ByoAudit.created_at < end,
                             ByoAudit.action.like("tool.%"))
                      .group_by(ByoAudit.action)).all()
    calls = db.execute(select(func.count(ByoAudit.id)).where(ByoAudit.owner_id == owner_id, ByoAudit.action == "call",
                                                             ByoAudit.created_at >= start, ByoAudit.created_at < end)).scalar_one()
    plan = plan_for(db, owner_id)
    return {"owner_id": owner_id, "plan": plan, "metered": PLANS[plan]["metered"], "start": start, "end": end,
            "calls": calls, "by_tool": {a.removeprefix("tool."): n for a, n in rows}}
