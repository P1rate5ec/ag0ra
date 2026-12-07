"""Per-agent, per-group grants. An external agent never inherits its owner's group reach.

A group tool works only when ALL of these hold, re-checked on every call:
the operator kill switch "agents" is off; the agent is active; an active grant exists for (agent, group) carrying the
needed scope; the grant's owner is still a member of the group; the group is open; and the group's ai_policy allows it
(humans_only: nothing; read: read and draft only; post: read, draft, post).
Owners create and revoke grants (humans only). Group admins can list and revoke any agent grant on their group.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group

from .models import AgentGroupGrant, ByoAgent

GRANT_SCOPES = ("read", "post", "draft")
# Which ai_policy values allow which grant scope.
POLICY_ALLOWS = {"read": ("read", "post"), "draft": ("read", "post"), "post": ("post",)}
PAUSED = "paused by operator"


def switch_on(db: Session, name: str) -> bool:
    """Operator kill switch (tripwire module). Missing module means the switch is off."""
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    return bool(tw.switch_on(db, name))


def require_switch_off(db: Session, name: str) -> None:
    if switch_on(db, name):
        raise HTTPException(status_code=503, detail=PAUSED)


def _active_grant(db: Session, agent_id: str, group_id: str) -> AgentGroupGrant | None:
    return db.execute(select(AgentGroupGrant).where(
        AgentGroupGrant.agent_id == agent_id, AgentGroupGrant.group_id == group_id, AgentGroupGrant.revoked_at.is_(None),
    ).order_by(AgentGroupGrant.created_at.desc())).scalars().first()


def _resolve_agent(db: Session, agent_id: str) -> ByoAgent | None:
    """Accepts a byoagent_agents.id or the agent's own users.id."""
    if not agent_id:
        return None
    a = db.get(ByoAgent, agent_id)
    if a is None:
        a = db.execute(select(ByoAgent).where(ByoAgent.user_id == agent_id)).scalar_one_or_none()
    return a


def usable_group(db: Session, agent_id: str, group_id: str, scope: str) -> Group | None:
    """The group if the agent may use it with `scope` right now, else None. See the module docstring."""
    if scope not in POLICY_ALLOWS or not group_id or switch_on(db, "agents"):
        return None
    agent = _resolve_agent(db, agent_id)
    if agent is None or agent.status != "active":
        return None
    grant = _active_grant(db, agent.id, group_id)
    if grant is None or scope not in (grant.scopes or []) or grant.owner_id != agent.owner_id:
        return None
    group = db.get(Group, group_id)
    if group is None or group.status != "open" or group.ai_policy not in POLICY_ALLOWS[scope]:
        return None
    if not core_groups.is_member(db, group_id, agent.owner_id):
        return None
    return group


def agent_has_group_grant(db: Session, agent_id: str, group_id: str, scope: str) -> bool:
    return usable_group(db, agent_id, group_id, scope) is not None


def granted_groups(db: Session, agent_id: str) -> list[tuple[Group, list[str]]]:
    """Groups this agent can currently use, with the scopes that are effective now (grant scopes the policy allows)."""
    rows = db.execute(select(AgentGroupGrant).where(AgentGroupGrant.agent_id == agent_id,
                                                    AgentGroupGrant.revoked_at.is_(None))).scalars().all()
    out = []
    for g in rows:
        eff = [s for s in GRANT_SCOPES if s in (g.scopes or []) and usable_group(db, agent_id, g.group_id, s) is not None]
        group = db.get(Group, g.group_id)
        if eff and group is not None:
            out.append((group, eff))
    return out


def grant_out(g: AgentGroupGrant) -> dict:
    return {"id": g.id, "agent_id": g.agent_id, "owner_id": g.owner_id, "group_id": g.group_id, "scopes": g.scopes,
            "granted_by": g.granted_by, "created_at": g.created_at, "revoked_at": g.revoked_at, "revoked_by": g.revoked_by}


def create_grant(db: Session, owner_id: str, agent_id: str, group_id: str, scopes: list[str]) -> AgentGroupGrant:
    """Owner (a human, checked by the route) lets one of their agents use one group. Replaces an existing active grant."""
    from . import service

    require_switch_off(db, "agent_grants")
    require_switch_off(db, "agents")
    scopes = sorted(set(scopes))
    if not scopes or any(s not in GRANT_SCOPES for s in scopes):
        raise BadRequest(f"scopes must be a non-empty subset of {', '.join(GRANT_SCOPES)}")
    agent = service.get_owned(db, owner_id, agent_id)
    if agent.status != "active":
        raise BadRequest("agent is revoked")
    group = db.get(Group, group_id)
    if group is None or group.status != "open" or not core_groups.is_member(db, group_id, owner_id):
        raise NotFound("group not found")
    if group.ai_policy == "humans_only":
        raise BadRequest("this group is humans-only: no AI agent may use it")
    if "post" in scopes and group.ai_policy != "post":
        raise BadRequest(f"this group's AI policy ({group.ai_policy}) does not allow AI posting")
    now = utcnow()
    for old in db.execute(select(AgentGroupGrant).where(AgentGroupGrant.agent_id == agent.id, AgentGroupGrant.group_id == group_id,
                                                        AgentGroupGrant.revoked_at.is_(None))).scalars():
        old.revoked_at, old.revoked_by = now, owner_id
    g = AgentGroupGrant(agent_id=agent.id, owner_id=owner_id, group_id=group_id, scopes=scopes, granted_by=owner_id)
    db.add(g)
    db.flush()
    service.audit(db, agent.id, owner_id, "group_grant.created", detail={"grant_id": g.id, "group_id": group_id, "scopes": scopes})
    return g


def list_for_agent(db: Session, owner_id: str, agent_id: str, include_revoked: bool = False) -> list[AgentGroupGrant]:
    from . import service

    service.get_owned(db, owner_id, agent_id)
    stmt = select(AgentGroupGrant).where(AgentGroupGrant.agent_id == agent_id, AgentGroupGrant.owner_id == owner_id)
    if not include_revoked:
        stmt = stmt.where(AgentGroupGrant.revoked_at.is_(None))
    return list(db.execute(stmt.order_by(AgentGroupGrant.created_at.desc())).scalars())


def _revoke(db: Session, g: AgentGroupGrant, by: str, why: str) -> AgentGroupGrant:
    from . import service

    if g.revoked_at is None:
        g.revoked_at, g.revoked_by = utcnow(), by
        db.flush()
        service.audit(db, g.agent_id, g.owner_id, "group_grant.revoked", detail={"grant_id": g.id, "group_id": g.group_id, "by": why})
    return g


def owner_revoke(db: Session, owner_id: str, grant_id: str) -> AgentGroupGrant:
    g = db.get(AgentGroupGrant, grant_id)
    if g is None or g.owner_id != owner_id:
        raise NotFound("grant not found")
    return _revoke(db, g, owner_id, "owner")


def list_for_group(db: Session, admin_id: str, group_id: str) -> list[dict]:
    """Group admins see every active agent grant on their group (agent name, never the owner's private data)."""
    core_groups.require_group_admin(db, group_id, admin_id)
    rows = db.execute(select(AgentGroupGrant).where(AgentGroupGrant.group_id == group_id, AgentGroupGrant.revoked_at.is_(None))
                      .order_by(AgentGroupGrant.created_at.desc())).scalars().all()
    out = []
    for g in rows:
        a = db.get(ByoAgent, g.agent_id)
        out.append({**grant_out(g), "agent_name": a.name if a else "", "agent_user_id": a.user_id if a else None, "is_ai": True})
    return out


def admin_revoke(db: Session, admin_id: str, group_id: str, grant_id: str) -> AgentGroupGrant:
    core_groups.require_group_admin(db, group_id, admin_id)
    g = db.get(AgentGroupGrant, grant_id)
    if g is None or g.group_id != group_id:
        raise NotFound("grant not found")
    return _revoke(db, g, admin_id, "group_admin")


def revoke_where(db: Session, *, agent_id: str | None = None, owner_id: str | None = None, group_id: str | None = None,
                 by: str = "system") -> int:
    """Bulk revoke (agent revoked, owner left a group, account deleted)."""
    stmt = select(AgentGroupGrant).where(AgentGroupGrant.revoked_at.is_(None))
    if agent_id:
        stmt = stmt.where(AgentGroupGrant.agent_id == agent_id)
    if owner_id:
        stmt = stmt.where(AgentGroupGrant.owner_id == owner_id)
    if group_id:
        stmt = stmt.where(AgentGroupGrant.group_id == group_id)
    rows = db.execute(stmt).scalars().all()
    for g in rows:
        _revoke(db, g, by, by)
    return len(rows)
