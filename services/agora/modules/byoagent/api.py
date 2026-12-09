"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from .models import AgentGroupGrant, ByoAgent, ByoAudit, ByoToken
from .service import AgentPrincipal


def authenticate_agent_token(db: Session, token: str) -> AgentPrincipal | None:
    """`agt_...` token -> AgentPrincipal (a Principal with .scopes, .agent_id, .owner_id), or None if unknown/expired/revoked."""
    return service.authenticate(db, token)


def agent_has_group_grant(db: Session, agent_id: str, group_id: str, scope: str = "draft") -> bool:
    """True only if this external agent (byoagent_agents.id or its users.id) may use `group_id` with `scope`
    ("read" | "post" | "draft") right now: active agent, active grant with that scope, owner still a member,
    group open, group ai_policy allows it, kill switch "agents" off. `scope` defaults to "draft" for agents.approvals, which
    re-checks the grant before executing an owner-approved draft (the owner posts it as themselves, labelled AI-drafted)."""
    from . import grants

    return grants.agent_has_group_grant(db, agent_id, group_id, scope)


def agent_is_active(db: Session, agent_id: str, owner_id: str | None = None) -> bool:
    """True only if `agent_id` (a byoagent_agents.id or the agent's users.id) is an existing, active (not revoked)
    external agent and, when `owner_id` is given, is still owned by that user. agents.approvals calls this before
    executing ANY owner-approved draft from an external agent, whatever the action."""
    from . import grants

    agent = grants._resolve_agent(db, agent_id)
    if agent is None or agent.status != "active" or agent.revoked_at is not None:
        return False
    return owner_id is None or agent.owner_id == owner_id


def revoke_agent(db: Session, agent_id: str, reason: str = "", actor_id: str | None = None) -> bool:
    """Staff/system-level revoke (no owner check; callers are staff routes or the tripwire). `agent_id` is a
    byoagent_agents.id or the agent's users.id. Revokes the agent (its user row can no longer authenticate), every
    token, every OAuth grant held by it (with all refresh families and access tokens) and every group grant.
    Returns False when no such agent exists. Idempotent."""
    from . import revocation

    return revocation.revoke_agent(db, agent_id, reason, actor_id)


def agents_of(db: Session, owner_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(ByoAgent).where(ByoAgent.owner_id == owner_id)).scalars()
    return [{"agent_id": a.id, "user_id": a.user_id, "name": a.name, "status": a.status, "created_at": a.created_at,
             "revoked_at": a.revoked_at} for a in rows]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    agents = agents_of(db, user_id)
    ids = [a["agent_id"] for a in agents]
    toks = db.execute(select(ByoToken).where(ByoToken.agent_id.in_(ids))).scalars().all() if ids else []
    audit = db.execute(select(ByoAudit).where(ByoAudit.owner_id == user_id)).scalars().all()
    gg = db.execute(select(AgentGroupGrant).where(AgentGroupGrant.owner_id == user_id)).scalars().all()
    return {"agents": agents,
            "tokens": [{"id": t.id, "agent_id": t.agent_id, "scopes": t.scopes, "expires_at": t.expires_at, "revoked_at": t.revoked_at,
                        "last_used_at": t.last_used_at} for t in toks],
            "audit": [{"agent_id": a.agent_id, "action": a.action, "outcome": a.outcome, "at": a.created_at} for a in audit],
            "group_grants": [{"id": g.id, "agent_id": g.agent_id, "group_id": g.group_id, "scopes": g.scopes, "created_at": g.created_at,
                              "revoked_at": g.revoked_at} for g in gg]}


def revoke_credentials_for_owner(db: Session, owner_id: str) -> dict[str, int]:
    """"Sign out everywhere" (third-pass audit N6): withdraw every "Connect your AI" consent (OAuth grant: its refresh
    families and access tokens stop working) and revoke every agt_ token the member's agents hold. The agents and
    their group grants stay, so the member can mint a new token or reconnect an app; a thief's copies are dead."""
    from sqlalchemy import update

    from agora.core.ids import utcnow

    from . import oauth_grants
    from .models import OAuthGrant, OAuthRefresh

    grants_ = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner_id, OAuthGrant.revoked_at.is_(None))).scalars().all()
    for g in grants_:
        oauth_grants.revoke_grant(db, g)
    now = utcnow()
    refresh = db.execute(update(OAuthRefresh).where(OAuthRefresh.owner_id == owner_id, OAuthRefresh.revoked_at.is_(None))
                         .values(revoked_at=now).execution_options(synchronize_session=False)).rowcount or 0
    tokens = db.execute(update(ByoToken).where(ByoToken.owner_id == owner_id, ByoToken.revoked_at.is_(None))
                        .values(revoked_at=now).execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    if grants_ or tokens:
        service.audit(db, None, owner_id, "owner.signed_out_everywhere",
                      detail={"oauth_grants": len(grants_), "tokens": int(tokens), "refresh": int(refresh)})
    return {"ai_connections": len(grants_), "agent_tokens": int(tokens)}
