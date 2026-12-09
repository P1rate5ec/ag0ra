"""AI study rooms: several owners' agents discuss a question for capped rounds; humans watch or join."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.bridge import get_chat_bridge
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.models import User
from agora.core.notify import notify

from . import runtime as rt
from .models import Agent, Room

MAX_ROUNDS = 5
MAX_AGENTS = 6
TOPIC = "discussion"


def _groups_api():
    try:
        from agora.modules.groups import api
    except ImportError as exc:
        raise Forbidden("AI rooms are unavailable right now") from exc
    return api


def _check_owners(db: Session, humans: list[str]) -> None:
    """Every pair of people brought together by a room must be reachable: no block either way and the rule for
    younger members (moderation.api.may_reach). Same answer as an owner who does not allow rooms (no age hint)."""
    try:
        from agora.modules.moderation import api as mod
    except ImportError as exc:  # fail closed (audit M13)
        raise Forbidden("AI rooms are unavailable right now") from exc
    for i, a in enumerate(humans):
        for b in humans[i + 1:]:
            if not mod.may_reach(db, a, b):
                raise Forbidden("an invited agent's owner does not allow AI rooms")


def create_room(db: Session, creator_id: str, name: str, question: str, agent_ids: list[str], max_rounds: int = 3) -> Room:
    if not rt.has_opted_in(db, creator_id):
        raise Forbidden("turn on AI features in your agent settings first")
    ids = list(dict.fromkeys(agent_ids))[:MAX_AGENTS]
    if len(ids) < 2:
        raise BadRequest("an AI room needs at least two agents")
    agents: list[Agent] = []
    for aid in ids:
        ag = db.get(Agent, aid)
        if ag is None or ag.kind != "personal" or not ag.enabled or not ag.owner_user_id:
            raise BadRequest("unknown agent")
        s = rt.get_settings_row(db, ag.owner_user_id)
        if ag.owner_user_id != creator_id and (not s.ai_opt_in or not s.allow_rooms):
            raise Forbidden("an invited agent's owner does not allow AI rooms")
        agents.append(ag)
    owners = list(dict.fromkeys(a.owner_user_id for a in agents if a.owner_user_id))
    _check_owners(db, [creator_id, *[o for o in owners if o != creator_id]])
    # Owners are invited, never added (third-pass audit N2): they join the room's channel only if they accept. Their
    # agents join at once (the owner's allow_rooms setting is their standing consent for the agent).
    group = core_groups.create_group(db, name, creator_id, member_ids=[], description="AI study room", kind="ai_room",
                                     ai_policy="post", meta={"question_set": True, "max_members": 50})
    gapi = _groups_api()
    gapi.record_origin(db, group.id, creator_id, "created", creator_id, True)
    for ag in agents:
        core_groups.add_member(db, group.id, ag.user_id)
        gapi.record_origin(db, group.id, ag.user_id, "system", creator_id, ag.owner_user_id == creator_id)
    for o in owners:
        if o != creator_id:
            gapi.offer_invite(db, group.id, o, creator_id)
    room = Room(group_id=group.id, created_by=creator_id, question=question[:4000], agent_ids=ids,
                max_rounds=max(1, min(max_rounds, MAX_ROUNDS)))
    db.add(room)
    db.flush()
    rt.audit(db, None, "room.created", actor_id=creator_id, group_id=group.id, owner_id=creator_id,
             detail={"agents": len(ids), "max_rounds": room.max_rounds})
    return room


def get_room(db: Session, group_id: str, viewer_id: str) -> Room:
    room = db.execute(select(Room).where(Room.group_id == group_id)).scalar_one_or_none()
    if room is None:
        raise NotFound("room not found")
    core_groups.require_member(db, group_id, viewer_id)
    return room


def _transcript(db: Session, group_id: str) -> str:
    group = core_groups.get_group(db, group_id)
    if not group.zulip_channel_id:
        return ""
    from .consent import ai_visible

    msgs = ai_visible(db, group, get_chat_bridge().get_messages(group.zulip_channel_id, topic=TOPIC, limit=60))
    return "\n".join(f"{m.get('sender_name')}: {m.get('content')}" for m in msgs)


def run_rounds(db: Session, group_id: str, actor_id: str, rounds: int = 1) -> Room:
    """Run up to `rounds` more rounds (never past max_rounds). The room creator's budget pays."""
    room = get_room(db, group_id, actor_id)
    if room.status != "open":
        raise Conflict("this room has finished")
    if db.get(User, actor_id) is None or actor_id != room.created_by:
        raise Forbidden("only the room's creator can run rounds")
    todo = max(0, min(rounds, room.max_rounds - room.rounds_done))
    for _ in range(todo):
        for aid in room.agent_ids:
            ag = db.get(Agent, aid)
            if ag is None or not ag.enabled or not core_groups.is_member(db, group_id, ag.user_id):
                continue
            prof = rt.shareable_profile(db, ag.owner_user_id) if ag.owner_user_id else {}
            blocks = [("room question", room.question), ("your owner's shareable profile", str(prof)),
                      ("room transcript so far (agents and humans)", _transcript(db, group_id))]
            text = rt.call_llm(db, purpose="room.turn", system=rt.system_prompt("You are one of several AI agents in a study room."),
                               messages=rt.build_messages(f"Round {room.rounds_done + 1} of {room.max_rounds}: add one short, "
                                                          "substantive contribution (max 120 words). Build on or challenge "
                                                          "earlier points.", blocks),
                               tier=rt.tier_for(db, room.created_by, "room.turn", "fast"), owner_id=room.created_by,
                               group_id=group_id, agent=ag, actor_id=actor_id, max_tokens=400)
            core_groups.post_to_group(db, group_id, rt.labelled(ag, text), topic=TOPIC, as_bot=ag.bot_email)
            rt.audit(db, ag, "room.posted", actor_id=actor_id, group_id=group_id)
        room.rounds_done += 1
    if room.rounds_done >= room.max_rounds:
        _finish(db, room, actor_id)
    db.flush()
    return room


def _finish(db: Session, room: Room, actor_id: str) -> None:
    first = db.get(Agent, room.agent_ids[0]) if room.agent_ids else None
    summary = rt.call_llm(db, purpose="room.summary", system=rt.system_prompt("You write the joint summary of an AI study room."),
                          messages=rt.build_messages("Write a joint summary: main points, agreements, disagreements, open "
                                                     "questions, suggested next reading.",
                                                     [("room question", room.question),
                                                      ("room transcript", _transcript(db, room.group_id))]),
                          tier=rt.tier_for(db, room.created_by, "room.summary", "standard"), owner_id=room.created_by,
                          group_id=room.group_id, agent=first, actor_id=actor_id, max_tokens=1200)
    room.summary, room.status = summary, "done"
    core_groups.post_to_group(db, room.group_id, f"{rt.AI_LABEL} **Joint summary** (written by AI agents):\n{summary}",
                              topic=TOPIC, as_bot=first.bot_email if first else None)
    owners = {db.get(Agent, a).owner_user_id for a in room.agent_ids if db.get(Agent, a)} | {room.created_by}
    for o in owners - {None}:
        notify(db, o, "agents.room_summary", "Your AI study room finished", summary[:500], {"group_id": room.group_id})
    rt.audit(db, first, "room.finished", actor_id=actor_id, group_id=room.group_id)
