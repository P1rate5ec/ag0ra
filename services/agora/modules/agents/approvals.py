"""Approval binding and single-use consumption for anything an AI agent does in its owner's name.

When the human approves, the row is bound to: the actor (agent id + owner id), the action name, the target
(group / user / request id), a sha256 hash of the normalized parameters, the approval policy version, and an
expiry. Execution is a single conditional UPDATE (sets consumed_at, only if approved, not expired and not yet
consumed): exactly one caller can win, on Postgres and SQLite alike. The executed parameters must hash-match
the approved ones, and the owner's authority is checked again at execution time (membership, group AI policy,
agent still enabled / granted, owner still opted in, nobody blocked, operator kill switch "agents" off).
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from agora.core import events
from agora.core import groups as core_groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group, User

from . import runtime as rt
from .gateway import require_not_paused
from .models import APPROVAL_POLICY_VERSION, Agent, Approval

log = logging.getLogger("agora.agents")

TARGET_KEY = {"post": "group_id", "intro_note": "target_user_id", "connect_request": "target_user_id",
              "accept_request": "request_id"}


def target_of(action: str, payload: dict[str, Any]) -> str | None:
    key = TARGET_KEY.get(action)
    val = (payload or {}).get(key) if key else None
    return str(val) if val else None


def normalize(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop empty values and strip surrounding whitespace from strings, so equivalent payloads hash the same."""
    out: dict[str, Any] = {}
    for k, v in sorted((payload or {}).items()):
        if isinstance(v, str):
            v = v.strip()
        if v is None or v == "":
            continue
        out[str(k)] = v
    return out


def params_hash(owner_id: str, agent_id: str | None, action: str, target_id: str | None, payload: dict[str, Any],
                policy_version: str) -> str:
    blob = json.dumps({"owner": owner_id, "agent": agent_id or "", "action": action, "target": target_id or "",
                       "params": normalize(payload), "policy": policy_version},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def hash_of(appr: Approval, payload: dict[str, Any] | None = None) -> str:
    p = appr.payload if payload is None else payload
    return params_hash(appr.owner_id, appr.agent_id, appr.action, target_of(appr.action, p), p, appr.policy_version)


def approve(db: Session, owner_id: str, approval_id: str, edited_text: str | None = None) -> Approval:
    """pending -> approved, binding the (possibly edited) parameters. Conditional, so it cannot race a reject."""
    appr = db.get(Approval, approval_id)
    if appr is None or appr.owner_id != owner_id:
        raise NotFound("approval not found")
    payload = dict(appr.payload or {})
    if edited_text is not None:
        payload["text"] = edited_text
    screen_text(str(payload.get("text") or ""))  # audit N9: the approved (possibly edited) text is what goes out
    now = utcnow()
    target = target_of(appr.action, payload)
    digest = params_hash(owner_id, appr.agent_id, appr.action, target, payload, APPROVAL_POLICY_VERSION)
    res = db.execute(update(Approval)
                     .where(Approval.id == approval_id, Approval.owner_id == owner_id, Approval.status == "pending",
                            Approval.expires_at > now)
                     .values(status="approved", decided_at=now, payload=payload, target_id=target, params_hash=digest,
                             policy_version=APPROVAL_POLICY_VERSION)
                     .execution_options(synchronize_session=False))
    db.refresh(appr)
    if res.rowcount != 1:
        raise Conflict("approval expired" if appr.status == "pending" else "already decided")
    return appr


def screen_text(text: str) -> None:
    """The content filter for AI-drafted text a human approved: refused (400) when it fails, so contact harvesting,
    threats or scams can never go out through the AI path. The member can still write it themselves in the chat,
    where the normal filters and the teen rule apply. Fails closed in production when moderation is missing."""
    if not text.strip():
        return
    try:
        from agora.modules.moderation import api as moderation_api
    except ImportError:
        from agora.core.config import get_settings

        if get_settings().is_production:
            raise Forbidden("the content filter is unavailable") from None
        return
    allowed, reasons = moderation_api.check_text(text)
    if not allowed:
        raise BadRequest("this text is not allowed: " + ", ".join(reasons))


def reject(db: Session, owner_id: str, approval_id: str) -> Approval:
    appr = db.get(Approval, approval_id)
    if appr is None or appr.owner_id != owner_id:
        raise NotFound("approval not found")
    res = db.execute(update(Approval).where(Approval.id == approval_id, Approval.status == "pending")
                     .values(status="rejected", decided_at=utcnow()).execution_options(synchronize_session=False))
    db.refresh(appr)
    if res.rowcount != 1:
        raise Conflict("already decided")
    return appr


def consume(db: Session, owner_id: str, approval_id: str) -> Approval:
    """The single-use gate: one conditional UPDATE, rowcount must be 1. A second (or concurrent) call gets 409."""
    now = utcnow()
    res = db.execute(update(Approval)
                     .where(Approval.id == approval_id, Approval.owner_id == owner_id, Approval.status == "approved",
                            Approval.expires_at > now, Approval.consumed_at.is_(None))
                     .values(consumed_at=now)
                     .execution_options(synchronize_session=False))
    appr = db.get(Approval, approval_id)
    if appr is not None:
        db.refresh(appr)
    if res.rowcount != 1 or appr is None:
        raise Conflict("approval is not executable (already used, expired, or not approved)")
    return appr


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation_api
    except ImportError:
        return False
    return bool(moderation_api.is_blocked(db, a, b))


def _external_agent_granted(db: Session, agent_id: str, group_id: str) -> bool:
    """BYO/external agents: the grant must still be active. Missing byoagent API (parallel build) skips the check."""
    try:
        from agora.modules.byoagent.api import agent_has_group_grant  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        return True
    return bool(agent_has_group_grant(db, agent_id, group_id))


def _external_agent_active(db: Session, agent_id: str, owner_id: str) -> bool:
    """BYO/external agents must still exist, be active and belong to the approving owner, for EVERY action.
    Fails closed: an external agent id with no byoagent module to vouch for it is not trusted."""
    try:
        from agora.modules.byoagent.api import agent_is_active  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        return False
    return bool(agent_is_active(db, agent_id, owner_id))


def reauthorize(db: Session, appr: Approval) -> None:
    """Re-check, at execution time, everything the approval relied on. Raises 403/409 when anything changed."""
    if appr.policy_version != APPROVAL_POLICY_VERSION:
        raise Conflict("approval was made under an older policy; ask your agent to draft it again")
    owner = db.get(User, appr.owner_id)
    if owner is None or owner.status != "active" or owner.is_agent:
        raise Forbidden("the approving account is not active")
    agent = db.get(Agent, appr.agent_id) if appr.agent_id else None
    if agent is not None:  # built-in personal agent
        if not agent.enabled or agent.owner_user_id != appr.owner_id:
            raise Forbidden("this agent is no longer active for you")
        if not rt.has_opted_in(db, appr.owner_id):
            raise Forbidden("AI features are turned off in your settings")
    elif appr.agent_id and not _external_agent_active(db, appr.agent_id, appr.owner_id):
        raise Forbidden("this agent is no longer active for you")
    p = appr.payload or {}
    if appr.action == "post":
        gid = p.get("group_id") or ""
        group = db.get(Group, gid)
        if group is None or group.status != "open" or not core_groups.is_member(db, gid, appr.owner_id):
            raise Forbidden("you are no longer a member of that group")
        # Same rule as drafting (byoagent draft_group_post): an AI-drafted, human-approved post is sent as the
        # member, so it is allowed unless the group is humans-only.
        if group.ai_policy == "humans_only":
            raise Forbidden("this group's AI policy no longer allows AI-drafted posts")
        if agent is None and appr.agent_id and not _external_agent_granted(db, appr.agent_id, gid):
            raise Forbidden("this agent no longer has access to that group")
    target_user = p.get("target_user_id")
    if appr.action in ("intro_note", "connect_request") and target_user and _blocked(db, appr.owner_id, target_user):
        raise Forbidden("not available")


def execute(db: Session, owner_id: str, approval_id: str) -> Approval:
    """Consume once, verify the binding, re-authorize, then act. Any failure raises; the route's transaction is
    rolled back, so nothing is half-done and the consumption is undone with it."""
    require_not_paused(db)
    appr = consume(db, owner_id, approval_id)
    if not appr.params_hash or hash_of(appr) != appr.params_hash or target_of(appr.action, appr.payload) != appr.target_id:
        raise Conflict("approved parameters changed; nothing was executed")
    reauthorize(db, appr)
    _act(db, appr)
    return appr


def _act(db: Session, appr: Approval) -> None:
    p = appr.payload or {}
    screen_text(str(p.get("text") or ""))  # again at execution: filters may have changed since approval
    if appr.action == "post" and p.get("group_id"):
        _post_as_owner(db, appr.owner_id, p["group_id"], f"{p.get('text', '')}\n\n_(drafted with AI, approved by the author)_",
                       p.get("topic") or "general")
    elif appr.action in ("connect_request", "accept_request", "intro_note"):
        try:
            from agora.modules.requests import api as requests_api
        except ImportError:
            requests_api = None  # type: ignore[assignment]
            log.info("requests module unavailable; approval published as event only")
        fn = getattr(requests_api, "create_request" if appr.action != "accept_request" else "accept_request", None)
        if fn is not None:
            if appr.action == "accept_request":
                fn(db, p.get("request_id"), appr.owner_id)
            else:
                fn(db, appr.owner_id, p.get("target_user_id"), p.get("text", ""))
    events.publish(db, "agents.approval_approved", {"approval_id": appr.id, "owner_id": appr.owner_id,
                                                    "action": appr.action, "payload": p})


def _post_as_owner(db: Session, owner_id: str, group_id: str, content: str, topic: str) -> None:
    """Audit N9: the approved post is sent AS the member (so the chat engine's inbound filters, the teen rule and
    reports see a real author), never as an anonymous system message. Bridges without per-user posting name the
    author in the text."""
    from agora.core.bridge import get_chat_bridge

    group = core_groups.get_group(db, group_id)
    owner = db.get(User, owner_id)
    chat = get_chat_bridge()
    send_as = getattr(chat, "send_as_user", None)
    if group.zulip_channel_id and owner is not None and owner.zulip_user_id and send_as is not None:
        send_as(owner.zulip_user_id, group.zulip_channel_id, content, topic=topic)
        return
    name = (owner.display_name if owner else "") or "A member"
    core_groups.post_to_group(db, group_id, f"**{name}** (via Agora): {content}", topic=topic)
