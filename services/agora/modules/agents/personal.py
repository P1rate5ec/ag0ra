"""Personal agents (Phase 2): catch-up briefs, drafts, people suggestions, the approvals queue, pre-screening."""
from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.bridge import get_chat_bridge
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.models import User
from agora.core.notify import notify

from . import runtime as rt
from .consent import ai_visible
from .models import Agent, Approval, Prescreen

MAX_PRESCREEN_TURNS = 4
APPROVAL_ACTIONS = ("post", "intro_note", "connect_request", "accept_request")

log = logging.getLogger("agora.agents")


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation_api

        return bool(moderation_api.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001 - moderation not built yet: assume not blocked
        return False


def get_personal(db: Session, owner_id: str) -> Agent | None:
    return db.execute(select(Agent).where(Agent.owner_user_id == owner_id, Agent.kind == "personal",
                                          Agent.enabled.is_(True))).scalar_one_or_none()


def require_personal(db: Session, owner_id: str) -> Agent:
    owner = db.get(User, owner_id)
    if owner is None or owner.status != "active":
        raise Forbidden("this account is not active")
    if not rt.has_opted_in(db, owner_id):
        raise Forbidden("turn on AI features in your agent settings first")
    agent = get_personal(db, owner_id)
    if agent is None:
        raise NotFound("you have no personal agent yet")
    return agent


def create_personal(db: Session, owner_id: str, name: str | None = None) -> Agent:
    if not rt.has_opted_in(db, owner_id):
        raise Forbidden("turn on AI features in your agent settings first")
    existing = get_personal(db, owner_id)
    if existing:
        return existing
    owner = db.get(User, owner_id)
    return rt.create_agent(db, "personal", name or f"{(owner.display_name if owner else '') or 'My'} agent".strip(),
                           owner_user_id=owner_id)


def _ask(db: Session, agent: Agent, purpose: str, task: str, blocks: list[tuple[str, str]], max_tokens: int = 1200,
         owner_id: str | None = None) -> str:
    owner = owner_id or agent.owner_user_id
    tier = rt.tier_for(db, owner, f"personal.{purpose}", "standard")
    extra = "You are a personal research agent working for one person (your owner). Only use what you are given."
    return rt.call_llm(db, purpose=f"personal.{purpose}", system=rt.system_prompt(extra),
                       messages=rt.build_messages(task, blocks), tier=tier, owner_id=owner, agent=agent,
                       actor_id=agent.owner_user_id, max_tokens=max_tokens)


def brief(db: Session, owner_id: str, period: str = "weekly") -> str:
    agent = require_personal(db, owner_id)
    chat = get_chat_bridge()
    blocks: list[tuple[str, str]] = []
    limit = 30 if period == "daily" else 80
    for g in core_groups.groups_of(db, owner_id):
        if g.ai_policy == "humans_only" or not g.zulip_channel_id or g.status != "open":
            continue
        msgs = ai_visible(db, g, chat.get_messages(g.zulip_channel_id, limit=limit))  # audit N9: consented, forward only
        if msgs:
            text = "\n".join(f"- [{m.get('topic') or 'general'}] {m.get('sender_name')}: {m.get('content')}" for m in msgs)
            blocks.append((f"messages in group '{g.name}'", text))
    if not blocks:
        return "Nothing new in your groups."
    text = _ask(db, agent, "brief", f"Write a {period} catch-up brief for the owner: per group, what was discussed, "
                "decisions, questions addressed to them, and papers mentioned.", blocks, 1500)
    rt.audit(db, agent, "personal.brief", actor_id=owner_id, detail={"groups": len(blocks), "period": period})
    notify(db, owner_id, "agents.brief", f"Your {period} brief is ready", "", {"agent_id": agent.id})
    return text


def recipient_profile(db: Session, owner_id: str, target_id: str) -> dict:
    """What an intro draft may know about the recipient (audit N9): nothing beyond the name unless the recipient turned
    AI on, and then only fields that are both AI-shareable and visible to the owner (profile.api.visible_profile)."""
    target = db.get(User, target_id)
    out: dict = {"display_name": target.display_name if target else ""}
    if target is None or not rt.has_opted_in(db, target_id):
        return out
    try:
        from agora.modules.profile import api as profile_api

        seen = profile_api.visible_profile(db, target_id, owner_id) or {}
    except Exception:  # noqa: BLE001 - profile module missing: share nothing more
        return out
    shareable = rt.shareable_profile(db, target_id)
    out.update({k: v for k, v in shareable.items() if k in seen and k not in ("user_id", "display_name")})
    return out


def _create_approval(db: Session, agent: Agent, action: str, payload: dict) -> Approval:
    appr = Approval(owner_id=agent.owner_user_id or "", agent_id=agent.id, action=action, payload=payload, status="pending")
    db.add(appr)
    db.flush()
    rt.audit(db, agent, "approval.created", detail={"action": action, "approval_id": appr.id})
    notify(db, appr.owner_id, "agents.approval", "Your AI agent drafted something for you to review", "", {"approval_id": appr.id})
    return appr


def draft(db: Session, owner_id: str, kind: str, instructions: str, group_id: str | None = None,
          target_user_id: str | None = None, topic: str | None = None) -> Approval:
    agent = require_personal(db, owner_id)
    if kind not in ("post", "intro_note"):
        raise BadRequest("kind must be post or intro_note")
    blocks: list[tuple[str, str]] = [("owner's shareable profile", json.dumps(rt.shareable_profile(db, owner_id))),
                                     ("owner's instructions", instructions)]
    if kind == "post":
        if not group_id:
            raise BadRequest("group_id required for a post")
        core_groups.require_member(db, group_id, owner_id)
        task = "Draft a short chat post for the owner to review and send themselves."
    else:
        if not target_user_id:
            raise BadRequest("target_user_id required for an intro note")
        if _blocked(db, owner_id, target_user_id):
            raise Forbidden("not available")
        blocks.append(("recipient's shareable profile", json.dumps(recipient_profile(db, owner_id, target_user_id))))
        task = "Draft a short, friendly intro note from the owner to the recipient, for the owner to review."
    text = _ask(db, agent, f"draft_{kind}", task, blocks)
    return _create_approval(db, agent, kind, {"text": text, "group_id": group_id, "topic": topic or "general",
                                              "target_user_id": target_user_id})


def propose_action(db: Session, owner_id: str, action: str, payload: dict) -> Approval:
    """Agents propose connect requests / accepts in the owner's name; a human must approve."""
    agent = require_personal(db, owner_id)
    if action not in APPROVAL_ACTIONS:
        raise BadRequest("unknown action")
    return _create_approval(db, agent, action, payload)


def list_approvals(db: Session, owner_id: str, status: str | None = "pending") -> list[Approval]:
    stmt = select(Approval).where(Approval.owner_id == owner_id)
    if status:
        stmt = stmt.where(Approval.status == status)
    return list(db.execute(stmt.order_by(Approval.created_at.desc())).scalars().all())


def decide(db: Session, owner_id: str, approval_id: str, approve: bool, edited_text: str | None = None) -> Approval:
    """Approve (bind + execute exactly once, see `approvals.py`) or reject a pending approval."""
    from . import approvals

    if not approve:
        appr = approvals.reject(db, owner_id, approval_id)
    else:
        appr = approvals.approve(db, owner_id, approval_id, edited_text)
    agent = db.get(Agent, appr.agent_id) if appr.agent_id else None
    rt.audit(db, agent, f"approval.{appr.status}", actor_id=owner_id, owner_id=owner_id,
             detail={"action": appr.action, "approval_id": appr.id})
    if approve:
        approvals.execute(db, owner_id, approval_id)
        rt.audit(db, agent, "approval.executed", actor_id=owner_id, owner_id=owner_id,
                 detail={"action": appr.action, "approval_id": appr.id})
    return appr


def suggest_people(db: Session, owner_id: str, limit: int = 5) -> list[dict]:
    agent = require_personal(db, owner_id)
    prof = rt.shareable_profile(db, owner_id)
    text = " ".join(str(v) for v in prof.values())
    try:
        from agora.modules.matching import api as matching_api

        hits = matching_api.search_people(db, text, exclude_user_ids=(owner_id,), limit=limit * 2, viewer_id=owner_id,
                                          basis="matching")  # own-profile query; why names only what owner sees
    except Exception:  # noqa: BLE001
        hits = []
    out = [h for h in hits if not _blocked(db, owner_id, h["user_id"])
           and not (db.get(User, h["user_id"]) and db.get(User, h["user_id"]).is_agent)][:limit]
    rt.audit(db, agent, "personal.suggest_people", actor_id=owner_id, detail={"count": len(out)})
    return out


def prescreen(db: Session, owner_id: str, other_id: str, turns: int = MAX_PRESCREEN_TURNS) -> Prescreen:
    """Two personal agents compare shareable fields over capped turns, then each reports privately to its human."""
    if other_id == owner_id:
        raise BadRequest("cannot pre-screen yourself")
    if _blocked(db, owner_id, other_id):
        raise Forbidden("not available")
    a = require_personal(db, owner_id)
    b = get_personal(db, other_id)
    other_settings = rt.get_settings_row(db, other_id)
    if b is None or not other_settings.ai_opt_in or not other_settings.allow_prescreen:
        raise Forbidden("the other person's agent does not take part in pre-screening")
    turns = max(2, min(turns, MAX_PRESCREEN_TURNS))
    prof = {owner_id: json.dumps(rt.shareable_profile(db, owner_id)), other_id: json.dumps(rt.shareable_profile(db, other_id))}
    log: list[dict] = []
    for i in range(turns):
        speaker, me = (a, owner_id) if i % 2 == 0 else (b, other_id)
        blocks = [("your owner's shareable profile", prof[me])] + [
            (f"message from {'your own earlier turn' if t['agent_id'] == speaker.id else 'the other agent'}", t["text"]) for t in log]
        text = _ask(db, speaker, "prescreen_turn", "You are pre-screening a possible research connection with another person's "
                    "agent. In 2-4 sentences, share relevant work and goals from your owner's shareable profile and respond "
                    "to the other agent. Do not make commitments or send requests.", blocks, 400, owner_id=owner_id)
        log.append({"agent_id": speaker.id, "text": text[:1500]})
    reports = {}
    for agent, me in ((a, owner_id), (b, other_id)):
        blocks = [("your owner's shareable profile", prof[me])] + [("pre-screen conversation", "\n".join(
            f"{'you' if t['agent_id'] == agent.id else 'other agent'}: {t['text']}" for t in log))]
        text = _ask(db, agent, "prescreen_report", "Privately tell your owner whether this connection looks worth it. "
                    "Start with 'Verdict: worth it' or 'Verdict: not now', then say why in 2-3 sentences.", blocks, 400,
                    owner_id=owner_id)
        reports[me] = {"worth_it": "worth it" in text.lower()[:60], "text": text}
        notify(db, me, "agents.prescreen", "Your AI agent pre-screened a possible connection", "", {"with_user_id":
               other_id if me == owner_id else owner_id})
    ps = Prescreen(user_a=owner_id, user_b=other_id, turns=log, report_a=reports[owner_id], report_b=reports[other_id])
    db.add(ps)
    db.flush()
    rt.audit(db, a, "prescreen.done", actor_id=owner_id, detail={"prescreen_id": ps.id, "turns": len(log)})
    rt.audit(db, b, "prescreen.done", actor_id=owner_id, detail={"prescreen_id": ps.id, "turns": len(log)})
    return ps


def prescreen_view(ps: Prescreen, viewer_id: str) -> dict:
    """Each human sees only their own agent's report (and the shared turns)."""
    if viewer_id not in (ps.user_a, ps.user_b):
        raise NotFound("not found")
    mine = ps.report_a if viewer_id == ps.user_a else ps.report_b
    other = ps.user_b if viewer_id == ps.user_a else ps.user_a
    return {"id": ps.id, "with_user_id": other, "turns": ps.turns, "report": mine}
