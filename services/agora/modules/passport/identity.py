"""Look up agents of either kind (built-in `agents_agents` or bring-your-own `byoagent_agents`) without importing their services."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.notify import notify


def resolve(db: Session, agent_id: str) -> dict[str, Any] | None:
    """{agent_id, kind, user_id, owner_id, name, status, created_at, revoked_at} or None."""
    try:
        from agora.modules.byoagent.models import ByoAgent

        b = db.get(ByoAgent, agent_id)
        if b is not None:
            return {"agent_id": b.id, "kind": "byoagent", "user_id": b.user_id, "owner_id": b.owner_id, "name": b.name,
                    "status": b.status, "created_at": b.created_at, "revoked_at": b.revoked_at}
    except ImportError:
        pass
    try:
        from agora.modules.agents.models import Agent

        a = db.get(Agent, agent_id)
        if a is not None:
            return {"agent_id": a.id, "kind": "builtin:" + a.kind, "user_id": a.user_id, "owner_id": a.owner_user_id, "name": a.name,
                    "status": "active" if a.enabled else "revoked", "created_at": a.created_at, "revoked_at": None}
    except ImportError:
        pass
    return None


def is_blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return mod.is_blocked(db, a, b)
    except ImportError:
        return False


def pending_spend_approval(db: Session, info: dict, amount: int, purpose: str, cp: str, why: str) -> str | None:
    """Create (or reuse an identical pending) spend approval in the agents approvals queue."""
    try:
        from agora.modules.agents.models import Approval
    except ImportError:
        return None
    payload = {"amount_minor": amount, "purpose": purpose, "counterparty_id": cp, "reason": why, "via": "passport.allowance"}
    for a in db.execute(select(Approval).where(Approval.owner_id == info["owner_id"], Approval.agent_id == info["agent_id"],
                                               Approval.action == "spend", Approval.status == "pending")).scalars():
        if all((a.payload or {}).get(k) == payload[k] for k in ("amount_minor", "purpose", "counterparty_id")):
            return a.id
    appr = Approval(owner_id=info["owner_id"], agent_id=info["agent_id"], action="spend", payload=payload, status="pending")
    db.add(appr)
    db.flush()
    notify(db, info["owner_id"], "agents.approval", "Your AI agent wants to spend money: approval needed", "", {"approval_id": appr.id})
    return appr.id


def approved_spend(db: Session, info: dict, approval_id: str, amount: int, purpose: str, cp: str) -> tuple[bool, str]:
    try:
        from agora.modules.agents.models import Approval
    except ImportError:
        return False, "approvals unavailable"
    a = db.get(Approval, approval_id)
    if a is None or a.owner_id != info["owner_id"] or a.agent_id != info["agent_id"] or a.action != "spend":
        return False, "approval not found"
    if a.status != "approved":
        return False, f"approval is {a.status}"
    p = a.payload or {}
    if (p.get("amount_minor"), p.get("purpose"), p.get("counterparty_id")) != (amount, purpose, cp):
        return False, "approval does not match this spend"
    return True, ""


def owner_label(db: Session, owner_id: str | None, prefer: str) -> dict[str, Any]:
    if not owner_id:
        return {"kind": "system", "name": "Agora"}
    if prefer == "pen_name":
        try:
            from agora.modules.profile import api as profile

            p = profile.persona_for(db, owner_id)
        except ImportError:
            p = None
        if p:
            return {"kind": "pen_name", "name": p["pen_name"], "badges": p.get("badges", [])}
    from agora.core.models import User

    u = db.get(User, owner_id)
    return {"kind": "name", "name": (u.display_name if u else "") or "Agora member"}


def postable_groups(db: Session, info: dict) -> list:
    """Groups this agent may post in now. A BYO agent never inherits its owner's reach: only groups where it holds an
    active per-agent "post" grant (byoagent.api.agent_has_group_grant re-checks membership, policy and kill switch).
    Built-in agents: the owner's groups whose AI policy allows posting."""
    from agora.core import groups as core_groups

    owner = info.get("owner_id")
    if not owner:
        return []
    mine = [g for g in core_groups.groups_of(db, owner) if g.ai_policy == "post"]
    if info["kind"] != "byoagent":
        return mine
    try:
        from agora.modules.byoagent import api as byo
    except ImportError:
        return []  # fail closed
    return [g for g in mine if byo.agent_has_group_grant(db, info["agent_id"], g.id, "post")]


def scopes_and_groups(db: Session, info: dict) -> tuple[list[str], int]:
    """(permissions, number of groups it may post in)."""

    owner = info["owner_id"]
    if info["kind"] == "byoagent":
        from agora.core.ids import utcnow
        from agora.modules.byoagent.models import ByoToken

        scopes: set[str] = set()
        now = utcnow()
        for t in db.execute(select(ByoToken).where(ByoToken.agent_id == info["agent_id"], ByoToken.revoked_at.is_(None))).scalars():
            exp = t.expires_at
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp is None or exp > now:
                scopes |= set(t.scopes or [])
        n = len(postable_groups(db, info)) if owner and "groups.post" in scopes else 0
        return sorted(scopes), n
    perms = ["draft (needs owner approval)", "read groups it is in"]
    if info["kind"] == "builtin:group_assistant":
        perms = ["answer in its group (follows the group AI policy)"]
    return perms, 0


def track_record(db: Session, info: dict) -> dict[str, int]:
    aid = info["agent_id"]
    actions = granted = refused = pending = upheld = 0
    try:
        from agora.modules.byoagent.models import ByoAudit

        actions += len(db.execute(select(ByoAudit.id).where(ByoAudit.agent_id == aid, ByoAudit.action == "call", ByoAudit.outcome == "ok")).all())
    except ImportError:
        pass
    try:
        from agora.modules.agents.models import Approval, AuditLog

        actions += len(db.execute(select(AuditLog.id).where(AuditLog.agent_id == aid, AuditLog.action.not_like("approval.%"),
                                                           AuditLog.action != "agent.created")).all())
        for status in db.execute(select(Approval.status).where(Approval.agent_id == aid)).scalars():
            granted += status == "approved"
            refused += status == "rejected"
            pending += status == "pending"
    except ImportError:
        pass
    try:
        from agora.modules.moderation.models import Report

        for res in db.execute(select(Report.resolution).where(Report.target_kind == "agent", Report.target_id.in_([aid, info["user_id"]]),
                                                              Report.status == "resolved")).scalars():
            upheld += res not in (None, "dismiss")
    except ImportError:
        pass
    return {"actions": actions, "approvals_granted": granted, "approvals_refused": refused, "approvals_pending": pending,
            "reports_upheld": upheld}
