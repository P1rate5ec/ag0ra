"""Event subscriptions for byoagent."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import grants, oauth_grants, service
from .models import OAuthGrant


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        service.revoke_all_for_owner(db, uid)
        grants.revoke_where(db, owner_id=uid, by="account_deleted")


@subscribe("group.member_left")
def on_member_left(db: Session, payload: dict[str, Any]) -> None:
    """An owner who leaves a group takes their agents' grants with them (rejoining does not restore them)."""
    uid, gid = payload.get("user_id"), payload.get("group_id")
    if uid and gid:
        grants.revoke_where(db, owner_id=uid, group_id=gid, by="owner_left_group")


@subscribe("byoagent.revoked")
def on_agent_revoked(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("agent_id"):
        grants.revoke_where(db, agent_id=payload["agent_id"], by="agent_revoked")


@subscribe("user.deactivated")
@subscribe("user.banned")
@subscribe("account.deletion_scheduled")
def on_owner_inactive(db: Session, payload: dict[str, Any]) -> None:
    """Audit N17: deactivation, a ban or a scheduled deletion revokes every connected AI of the member: the agent
    identities and all their tokens, every group grant and every "Connect your AI" consent (refresh families too).
    Reactivating does not restore them: the member reconnects the apps they still want."""
    uid = payload.get("user_id")
    if not uid:
        return
    service.revoke_all_for_owner(db, uid)
    grants.revoke_where(db, owner_id=uid, by="account_inactive")
    for g in db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == uid, OAuthGrant.revoked_at.is_(None))).scalars().all():
        oauth_grants.revoke_grant(db, g)
