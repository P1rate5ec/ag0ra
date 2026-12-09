"""Group assistant: a shared AI member of a group, governed by the group's ai_policy."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.bridge import get_chat_bridge
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.models import Group, User

from . import consent
from . import runtime as rt
from .models import Agent

AGENT_CHAIN_CAP = 3  # consecutive replies triggered by other agents in one topic before the assistant goes quiet
MENTION_RE = re.compile(r"@\*{0,2}(assistant|ai)\b\*{0,2}", re.IGNORECASE)


def get_assistant(db: Session, group_id: str) -> Agent | None:
    return db.execute(select(Agent).where(Agent.group_id == group_id, Agent.kind == "group_assistant")).scalar_one_or_none()


def set_assistant(db: Session, group_id: str, actor_id: str, enabled: bool) -> dict:
    group = core_groups.get_group(db, group_id)
    core_groups.require_group_admin(db, group_id, actor_id)
    agent = get_assistant(db, group_id)
    if enabled:
        if group.ai_policy == "humans_only":
            raise Forbidden("this group is humans-only; AI agents cannot be installed")
        if agent is None:
            agent = rt.create_agent(db, "group_assistant", "Group Assistant", owner_user_id=None, group_id=group_id)
        agent.enabled = True
        core_groups.add_member(db, group_id, agent.user_id)
    elif agent is not None:
        agent.enabled = False
        core_groups.remove_member(db, group_id, agent.user_id)
    rt.audit(db, agent, "assistant.enabled" if enabled else "assistant.disabled", actor_id=actor_id, group_id=group_id)
    return {"group_id": group_id, "enabled": bool(agent and agent.enabled), "agent_user_id": agent.user_id if agent else None,
            "ai_policy": group.ai_policy}


def _active_assistant(db: Session, group: Group) -> Agent:
    agent = get_assistant(db, group.id)
    if agent is None or not agent.enabled:
        raise NotFound("the group assistant is not enabled for this group")
    if group.ai_policy == "humans_only":
        raise Forbidden("this group is humans-only")
    return agent


def _thread(db: Session, group: Group, topic: str | None, limit: int = 80) -> list[tuple[str, str]]:
    if not group.zulip_channel_id:
        return []
    # Audit N9: only messages written after the group allowed AI, from senders who agreed (consent.py).
    msgs = consent.ai_visible(db, group, get_chat_bridge().get_messages(group.zulip_channel_id, topic=topic, limit=limit))
    return [(f"chat message from {m.get('sender_name') or 'member'}", m.get("content") or "") for m in msgs]


def _chat_block(db: Session, group: Group, topic: str | None) -> list[tuple[str, str]]:
    lines = _thread(db, group, topic)
    if not lines:
        return []
    text = "\n".join(f"- {label.removeprefix('chat message from ')}: {content}" for label, content in lines)
    return [(f"group chat{' topic ' + topic if topic else ''}", text)]


def _llm(db: Session, agent: Agent, group: Group, purpose: str, task: str, blocks: list[tuple[str, str]],
         actor_id: str | None, topic: str | None = None, tier_owner: str | None = None) -> str:
    # Audit N9: memory is per asker, so one member's private question never reaches another member's answer.
    mem = rt.get_memory(db, agent.id, f"group:{group.id}:{topic or '*'}:{actor_id or 'group'}")
    tier = rt.tier_for(db, tier_owner, f"assistant.{purpose}", "fast" if purpose == "summarize" else "standard")
    text = rt.call_llm(db, purpose=f"assistant.{purpose}", system=rt.system_prompt("You are the shared assistant of a study group."),
                       messages=rt.build_messages(task, blocks, mem), tier=tier, group_id=group.id, agent=agent,
                       actor_id=actor_id, max_tokens=1200)
    rt.remember(db, mem, "assistant", f"[{purpose}] {text[:500]}")
    return text


def summarize(db: Session, group_id: str, topic: str | None = None, actor_id: str | None = None) -> str:
    group = core_groups.get_group(db, group_id)
    agent = _active_assistant(db, group)
    blocks = _chat_block(db, group, topic)
    if not blocks:
        return "There is nothing to summarize yet."
    return _llm(db, agent, group, "summarize", "Summarize the discussion above: key points, decisions, open questions, "
                "and list any papers mentioned.", blocks, actor_id, topic)


def answer(db: Session, group_id: str, question: str, asker_id: str, topic: str | None = None) -> str:
    group = core_groups.get_group(db, group_id)
    agent = _active_assistant(db, group)
    blocks = _chat_block(db, group, topic)[-1:] + [(f"question from member {asker_id}", question)]
    return _llm(db, agent, group, "answer", "Answer the member's question, using the group chat as context if relevant.",
                blocks, asker_id, topic, tier_owner=asker_id)


def _search_works(query: str) -> list[dict]:
    """DOI/arXiv id -> that paper; otherwise recent arXiv matches. [] when integrations is missing or down."""
    try:
        from agora.modules.integrations import api as integrations_api

        if integrations_api.parse_identifier(query):
            paper = integrations_api.resolve_paper(query)
            return [paper] if paper else []
        return list(integrations_api.new_arxiv_papers(query))[:5]
    except Exception:  # noqa: BLE001 - integrations may not exist yet
        return []


def find_papers(db: Session, group_id: str, query: str, asker_id: str) -> str:
    group = core_groups.get_group(db, group_id)
    agent = _active_assistant(db, group)
    works = _search_works(query)
    if works:
        lines = [f"- {w.get('title', '?')} ({w.get('year', 'n.d.')}){' doi:' + w['doi'] if w.get('doi') else ''}" for w in works]
        rt.audit(db, agent, "assistant.find_papers", actor_id=asker_id, group_id=group_id, detail={"results": len(works)})
        return "Papers found:\n" + "\n".join(lines)
    text = _llm(db, agent, group, "papers", "Suggest up to 5 well-known papers relevant to the request. Mark them clearly as "
                "unverified suggestions that members should check.", [(f"paper request from member {asker_id}", query)], asker_id)
    return text


def quiz(db: Session, group_id: str, topic: str | None, asker_id: str) -> str:
    group = core_groups.get_group(db, group_id)
    agent = _active_assistant(db, group)
    blocks = _chat_block(db, group, topic) or [("quiz topic", topic or "the group's subject")]
    return _llm(db, agent, group, "quiz", "Write a short 3-question quiz (with answers at the end) on the material above.",
                blocks, asker_id, topic)


def reading_schedule(db: Session, group_id: str, request: str, asker_id: str) -> str:
    group = core_groups.get_group(db, group_id)
    agent = _active_assistant(db, group)
    blocks = _chat_block(db, group, None)[-1:] + [(f"schedule request from member {asker_id}", request)]
    return _llm(db, agent, group, "schedule", "Propose a weekly reading schedule for the group based on the request.",
                blocks, asker_id)


def run_command(db: Session, group_id: str, text: str, asker_id: str, topic: str | None) -> str:
    body = MENTION_RE.sub("", text).strip()
    low = body.lower()
    if low.startswith(("summarize", "summary", "tl;dr")):
        return summarize(db, group_id, topic, asker_id)
    if low.startswith(("papers", "find papers", "find paper")):
        return find_papers(db, group_id, re.sub(r"^(find\s+)?papers?\s*(on|about)?", "", body, flags=re.IGNORECASE).strip() or body, asker_id)
    if low.startswith("quiz"):
        return quiz(db, group_id, topic, asker_id)
    if low.startswith(("schedule", "reading schedule")):
        return reading_schedule(db, group_id, body, asker_id)
    if not body:
        raise BadRequest("empty request")
    return answer(db, group_id, body, asker_id, topic)


def deliver(db: Session, group: Group, agent: Agent, asker_id: str, topic: str | None, text: str) -> str:
    """Post per policy: "post" -> in the topic; "read" -> DM to the asker only. Returns "posted" | "dm" | "none"."""
    try:
        from agora.modules.moderation import api as moderation_api

        allowed, _reasons = moderation_api.check_text(text)
    except Exception:  # noqa: BLE001 - moderation not built yet
        allowed = True
    if not allowed:
        rt.audit(db, agent, "assistant.withheld", actor_id=asker_id, group_id=group.id)
        text = "My reply was withheld by the content filter."
    content = rt.labelled(agent, text)
    if group.ai_policy == "post":
        core_groups.post_to_group(db, group.id, content, topic=topic or "general", as_bot=agent.bot_email)
        rt.audit(db, agent, "assistant.posted", actor_id=asker_id, group_id=group.id)
        return "posted"
    if group.ai_policy == "read":
        asker = db.get(User, asker_id)
        bot = rt.agent_user(db, agent)
        if asker and asker.zulip_user_id and bot and bot.zulip_user_id:
            chat = get_chat_bridge()
            cid = chat.open_dm([asker.zulip_user_id, bot.zulip_user_id], f"{rt.AI_LABEL} Private reply from {agent.name} (AI agent)")
            chat.send_dm(cid, content, as_bot=agent.bot_email)
            rt.audit(db, agent, "assistant.dm", actor_id=asker_id, group_id=group.id)
            return "dm"
    return "none"


def _strip_engine_mention(text: str, name: str) -> str:
    """Remove a chat-engine mention of the assistant ("@Group Assistant (AI)" or "@**Group Assistant (AI)|12**")."""
    pat = r"@_?\*{0,2}" + re.escape(name) + r"(?:\|\d+)?\*{0,2}"
    return re.sub(pat, "", text, flags=re.IGNORECASE).strip()


def on_chat_message(db: Session, payload: dict) -> None:
    """`chat.message` (bridge schema: user_id, group_id, text, topic, mentioned_user_ids). Triggered by "@assistant",
    "@ai", or a chat-engine mention of the assistant's own chat account."""
    group_id, text, sender = payload.get("group_id"), payload.get("text") or "", payload.get("user_id")
    if not group_id or not sender:
        return
    group = db.get(Group, group_id)
    agent = get_assistant(db, group_id) if group else None
    if group is None or agent is None or not agent.enabled or group.ai_policy == "humans_only":
        return
    if agent.user_id in (payload.get("mentioned_user_ids") or []):
        bot = rt.agent_user(db, agent)
        text = _strip_engine_mention(text, bot.display_name if bot else agent.name)
        text = f"@assistant {text}"
    elif not MENTION_RE.search(text):
        return
    if sender == agent.user_id or not core_groups.is_member(db, group_id, sender):
        return
    topic = payload.get("topic")
    mem = rt.get_memory(db, agent.id, f"chain:{group_id}:{topic or '*'}")
    sender_user = db.get(User, sender)
    if sender_user and sender_user.is_agent:
        if mem.agent_chain >= AGENT_CHAIN_CAP:
            rt.audit(db, agent, "assistant.loop_guard", group_id=group_id, detail={"topic": topic})
            return
        mem.agent_chain += 1
    else:
        mem.agent_chain = 0
    try:
        reply = run_command(db, group_id, text, sender, topic)
    except (rt.BudgetExceeded, rt.RateLimited) as exc:
        reply = f"I can't help right now ({exc.detail})."
    deliver(db, group, agent, sender, topic, reply)
