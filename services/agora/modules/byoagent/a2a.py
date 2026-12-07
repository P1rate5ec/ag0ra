"""Minimal A2A: public Agent Card and a JSON-RPC endpoint for the pre-screening handshake.

Spec status (checked 2026-12-05 by web search): A2A v1.0 exists (Agentic AI Foundation); cards live at
`/.well-known/agent-card.json` (v0.3 used `agent.json`), cards list `supportedInterfaces`, clients send an
`A2A-Version` header. UNVERIFIED: exact v1.0 JSON-RPC method strings. We accept both the v0.3 names
(`message/send`, `tasks/get`, `tasks/cancel`) and the v1.0 operation names (`SendMessage`, `GetTask`, `CancelTask`).
We do not implement streaming, push notifications or auth discovery beyond a bearer scheme.

Handshake: agent A sends structured data about what its owner offers and asks. Our side answers for the target
owner using only that owner's agent-shareable profile fields. At most MAX_TURNS turns. When done, each owner gets a
private notification and can read their own report. No connect request is ever sent.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.notify import notify

from . import service
from .models import A2ATask, ByoAgent
from .service import AgentPrincipal

MAX_TURNS = 4
ALLOWED_KEYS = ("fields", "topics", "methods", "goals", "offers", "asks")
SEND = ("message/send", "SendMessage")
GET = ("tasks/get", "GetTask")
CANCEL = ("tasks/cancel", "CancelTask")


def agent_card(agent: ByoAgent, base_url: str) -> dict:
    url = f"{base_url.rstrip('/')}/v1/byoagent/a2a/{agent.id}"
    return {
        "name": agent.name, "description": f"AI agent (not a human). {agent.description}"[:1000], "version": "1",
        "protocolVersion": "0.3.0", "url": url, "preferredTransport": "JSONRPC",
        "supportedInterfaces": [{"protocolBinding": "JSONRPC", "url": url, "protocolVersion": "1.0"}],
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}, "security": [{"bearer": []}],
        "skills": [{"id": "prescreen", "name": "Pre-screening handshake", "tags": ["matching"],
                    "description": "Compare what two people work on, in at most 4 structured turns. Shares only fields the owner "
                                   "marked agent-shareable. Never sends connect requests; results go privately to each owner."}],
    }


def _clean(data: Any) -> dict:
    if not isinstance(data, dict):
        raise ValueError("data part must be an object")  # noqa: TRY004
    out: dict[str, list[str]] = {}
    for k in ALLOWED_KEYS:
        v = data.get(k)
        if isinstance(v, str):
            v = [v]
        if isinstance(v, list):
            out[k] = [str(x).strip()[:200] for x in v[:10] if str(x).strip()]
    return out


def _prescreen_allowed(db: Session, owner_id: str) -> bool:
    """Fail closed: the target owner must have an explicit settings row with AI opted in AND pre-screening allowed
    (the same rule as agents.personal.prescreen). No row, or no agents module, means no."""
    try:
        from agora.modules.agents.models import AgentSettings
    except ImportError:
        return False
    s = db.execute(select(AgentSettings).where(AgentSettings.user_id == owner_id)).scalar_one_or_none()
    return s is not None and bool(s.ai_opt_in) and bool(s.allow_prescreen)


def _shareable(db: Session, owner_id: str) -> dict:
    try:
        from agora.modules.profile import api as profile

        prof = profile.agent_profile(db, owner_id) or {}
    except ImportError:
        prof = {}
    out: dict[str, list[str]] = {}
    for k in ("fields", "topics", "methods", "goals"):
        v = prof.get(k)
        if isinstance(v, str):
            v = [v]
        if isinstance(v, list):
            out[k] = [str(x)[:200] for x in v[:10]]
    return out


def _overlap(a: dict, b: dict) -> dict:
    res = {}
    for k in ("fields", "topics", "methods", "goals"):
        sa, sb = {x.lower() for x in a.get(k, [])}, {x.lower() for x in b.get(k, [])}
        if sa & sb:
            res[k] = sorted(sa & sb)
    return res


def _task_view(t: A2ATask, caller_agent_id: str) -> dict:
    state = {"working": "TASK_STATE_WORKING", "completed": "TASK_STATE_COMPLETED", "canceled": "TASK_STATE_CANCELED"}[t.state]
    mine = [x for x in t.turns if x["agent_id"] == caller_agent_id]
    return {"id": t.id, "status": {"state": state}, "turnsUsed": len(t.turns), "maxTurns": t.max_turns,
            "history": [{"role": "agent" if x["agent_id"] == caller_agent_id else "other-agent-untrusted", "parts": [{"data": x["data"]}]}
                        for x in t.turns],
            "artifacts": [] if t.state != "completed" else [{"name": "result", "parts": [{"text": "Completed. Your owner has the report."}]}],
            "yourTurns": len(mine)}


def send_message(db: Session, p: AgentPrincipal, target_agent_id: str, params: dict) -> dict:
    if "a2a.handshake" not in p.scopes:
        raise PermissionError("missing scope a2a.handshake")
    msg = params.get("message")
    if not isinstance(msg, dict):
        raise ValueError("message required")  # noqa: TRY004
    data = next((part.get("data") for part in msg.get("parts", []) if isinstance(part, dict) and "data" in part), None)
    cleaned = _clean(data)
    target = db.get(ByoAgent, target_agent_id)
    mine = db.get(ByoAgent, p.agent_id)
    if target is None or target.status != "active" or mine is None or target.id == mine.id or target.owner_id == mine.owner_id:
        raise LookupError("target agent not available")
    from agora.modules.moderation import api as mod

    if mod.is_blocked(db, mine.owner_id, target.owner_id) or not _prescreen_allowed(db, target.owner_id):
        raise LookupError("target agent not available")
    tid = msg.get("taskId")
    if tid:
        task = db.get(A2ATask, str(tid))
        if task is None or p.agent_id not in (task.initiator_agent_id,) or task.target_agent_id != target.id:
            raise LookupError("task not found")
        if task.state != "working":
            raise ValueError("task is not open")
    else:
        task = A2ATask(initiator_agent_id=mine.id, target_agent_id=target.id, turns=[], max_turns=MAX_TURNS)
        db.add(task)
        db.flush()
    turns = list(task.turns)
    if len(turns) + 2 > task.max_turns + 0:
        raise ValueError("turn limit reached")
    turns.append({"agent_id": mine.id, "data": cleaned})
    turns.append({"agent_id": target.id, "data": _shareable(db, target.owner_id)})
    task.turns = turns
    if len(turns) >= task.max_turns or msg.get("final") is True:
        task.state = "completed"
        _finish(db, task, mine, target)
    db.flush()
    service.audit(db, mine.id, mine.owner_id, "a2a.turn", detail={"task_id": task.id, "target": target.id})
    return _task_view(task, mine.id)


def _finish(db: Session, task: A2ATask, mine: ByoAgent, target: ByoAgent) -> None:
    mine_data = {k: v for t in task.turns if t["agent_id"] == mine.id for k, v in t["data"].items()}
    other = _shareable(db, target.owner_id)
    overlap = _overlap(mine_data, other)
    note = "overlap found" if overlap else "no overlap in shared fields"
    service.audit(db, mine.id, mine.owner_id, "a2a.completed", detail={"task_id": task.id, "overlap": bool(overlap)})
    # Each owner is told privately and only about their own side; no connect request is created.
    notify(db, mine.owner_id, "byoagent.prescreen", "Your AI agent finished a pre-screening", note, {"task_id": task.id, "overlap": overlap})
    notify(db, target.owner_id, "byoagent.prescreen", "An AI agent pre-screened against your agent profile", note, {"task_id": task.id})


def get_task(db: Session, p: AgentPrincipal, params: dict) -> dict:
    t = db.get(A2ATask, str(params.get("id", "")))
    if t is None or p.agent_id not in (t.initiator_agent_id, t.target_agent_id):
        raise LookupError("task not found")
    return _task_view(t, p.agent_id)


def cancel_task(db: Session, p: AgentPrincipal, params: dict) -> dict:
    t = db.get(A2ATask, str(params.get("id", "")))
    if t is None or p.agent_id != t.initiator_agent_id:
        raise LookupError("task not found")
    if t.state == "working":
        t.state = "canceled"
        db.flush()
    return _task_view(t, p.agent_id)


def handle(db: Session, p: AgentPrincipal, target_agent_id: str, body: Any) -> dict | None:
    rid = body.get("id") if isinstance(body, dict) else None
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    method, params = body["method"], body.get("params") or {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "invalid params"}}
    from .grants import PAUSED, switch_on

    if switch_on(db, "agents"):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": PAUSED}}
    reason = service.check_limits(db, p, "a2a")
    service.audit(db, p.agent_id, p.owner_id, "call", "limited" if reason else "ok", {"a2a": method[:30]})
    if reason:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": reason}}
    try:
        if method in SEND:
            res = {"task": send_message(db, p, target_agent_id, params)}
        elif method in GET:
            res = get_task(db, p, params)
        elif method in CANCEL:
            res = cancel_task(db, p, params)
        else:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
    except PermissionError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": str(exc)}}
    except LookupError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": str(exc)}}  # TaskNotFound-style
    except ValueError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": str(exc)}}
    return {"jsonrpc": "2.0", "id": rid, "result": res}


