"""Event subscriptions for the agents module."""
from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge
from agora.core.events import subscribe
from agora.core.models import User

from . import assistant, consent
from .models import Agent, AgentMemory, AgentSettings, Approval, AuditLog, Prescreen, Usage

log = logging.getLogger("agora.agents")


@subscribe("chat.message")
def on_chat_message(db: Session, payload: dict) -> None:
    assistant.on_chat_message(db, payload)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict) -> None:
    uid = payload.get("user_id")
    if not uid:
        return
    agents = list(db.execute(select(Agent).where(Agent.owner_user_id == uid)).scalars().all())
    for a in agents:
        a.enabled = False
        u = db.get(User, a.user_id)
        if u is not None:
            if u.zulip_user_id:
                try:
                    get_chat_bridge().deactivate_user(u.zulip_user_id)
                except Exception:  # noqa: BLE001
                    log.warning("could not deactivate agent bot")
            u.status = "deleted"
        db.execute(delete(AgentMemory).where(AgentMemory.agent_id == a.id))
    db.execute(delete(AgentSettings).where(AgentSettings.user_id == uid))
    db.execute(delete(Approval).where(Approval.owner_id == uid))
    db.execute(delete(Prescreen).where((Prescreen.user_a == uid) | (Prescreen.user_b == uid)))
    for u in db.execute(select(Usage).where(Usage.owner_id == uid)).scalars():
        u.owner_id = None
    # Keep the audit trail but drop the link to the person.
    for row in db.execute(select(AuditLog).where((AuditLog.owner_id == uid) | (AuditLog.actor_id == uid))).scalars():
        if row.owner_id == uid:
            row.owner_id = None
        if row.actor_id == uid:
            row.actor_id = None
    db.flush()


@subscribe("group.ai_policy_changed")
def on_ai_policy_changed(db: Session, payload: dict) -> None:
    """Audit N9: AI context is forward-only from the switch; members are told."""
    if payload.get("group_id") and payload.get("ai_policy"):
        consent.record_policy_change(db, str(payload["group_id"]), str(payload["ai_policy"]))


@subscribe("user.deactivated")
@subscribe("user.banned")
@subscribe("account.deletion_scheduled")
def on_owner_inactive(db: Session, payload: dict) -> None:
    """Audit N17: a deactivated, banned or leaving member's personal agents stop (turning AI on again later creates a
    fresh agent; nothing runs in their name meanwhile)."""
    uid = payload.get("user_id")
    if not uid:
        return
    for a in db.execute(select(Agent).where(Agent.owner_user_id == uid, Agent.enabled.is_(True))).scalars():
        a.enabled = False
    db.flush()
