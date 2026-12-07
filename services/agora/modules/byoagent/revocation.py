"""Revoking an agent from outside its owner's session: staff, the tripwire, or the owner disconnecting an AI app."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import NotFound

from . import grants, oauth_grants, service
from .models import OAuthGrant


def revoke_agent(db: Session, agent_id: str, reason: str = "", actor_id: str | None = None) -> bool:
    agent = grants._resolve_agent(db, agent_id)
    if agent is None:
        return False
    by = (actor_id or "system")[:64]
    grants.revoke_where(db, agent_id=agent.id, by=by)  # first, so revoked_by names the actor
    for g in db.execute(select(OAuthGrant).where(OAuthGrant.agent_id == agent.id, OAuthGrant.revoked_at.is_(None))).scalars().all():
        oauth_grants.revoke_grant(db, g)
    service._revoke(db, agent)  # status, user row -> deleted, every agt_ token; publishes byoagent.revoked
    service.audit(db, agent.id, agent.owner_id, "agent.revoked_by_staff", detail={"by": by, "reason": (reason or "")[:200]})
    return True


def disconnect_app(db: Session, owner_id: str, grant_id: str) -> OAuthGrant:
    """The member withdraws consent for one AI app: the OAuth grant and every token issued under it stop working, and
    the app's agent identity is revoked with its group grants (privacy first: reconnecting starts from nothing)."""
    g = db.get(OAuthGrant, grant_id)
    if g is None or g.owner_id != owner_id:
        raise NotFound("connection not found")
    if g.revoked_at is None:
        oauth_grants.revoke_grant(db, g)
        service.audit(db, g.agent_id, owner_id, "oauth.disconnected", detail={"grant_id": g.id, "client": g.client_id[:200]})
    agent = grants._resolve_agent(db, g.agent_id)
    if agent is not None and agent.owner_id == owner_id:
        grants.revoke_where(db, agent_id=agent.id, by=owner_id)
        service._revoke(db, agent)
    return g
