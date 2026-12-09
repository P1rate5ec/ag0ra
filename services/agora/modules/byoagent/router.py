"""Routes: owner management under /v1/byoagent, MCP at POST /v1/byoagent/mcp, A2A under /v1/byoagent/a2a."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_member_human
from agora.core.db import get_db, session_factory
from agora.core.errors import NotFound

from . import a2a, grants, mcp, oauth, service
from .models import A2ATask, ByoAgent, ByoAudit, ByoToken
from .service import AgentPrincipal

router = APIRouter(prefix="/byoagent", tags=["byoagent"])
log = logging.getLogger("agora.byoagent")


def _tripwire(token: str, request: Request | None) -> None:
    """A rejected agent token might be a honeytoken (decoy agt_ credential). Mirrors core.auth._tripwire: only on the
    rejection path, no DB work unless the token is decoy-shaped, own session so the hit survives the 401's rollback."""
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return
    if not token or not tw.looks_like_decoy(token):
        return
    ctx: dict = {}
    if request is not None:
        ctx = {"ip": request.client.host if request.client else None, "path": request.url.path,
               "user_agent": request.headers.get("user-agent", "")}
    s = session_factory()()
    try:
        tw.check_presented_token(s, token, ctx)
        s.commit()
    except Exception:  # the 401 must still be returned
        s.rollback()
        log.exception("tripwire check failed")
    finally:
        s.close()


def get_agent_principal(request: Request, authorization: str | None = Header(default=None),
                        db: Session = Depends(get_db)) -> AgentPrincipal:
    """Authenticate `Authorization: Bearer agt_...`. Human and dev tokens are refused here."""
    token = authorization.split(" ", 1)[1].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    p = service.authenticate(db, token)
    if p is None:
        # The 401 below rolls this request back anyway; release its pooled connection NOW so the tripwire's own session
        # never waits for a second connection while this one is held (pool self-deadlock under concurrent bad tokens).
        db.rollback()
        _tripwire(token, request)
        # resource_metadata lets MCP clients (Claude, ChatGPT, IDEs) find Agora's sign-in and connect with one URL.
        challenge = f'Bearer resource_metadata="{oauth.resource_metadata_url()}", scope="{" ".join(service.DEFAULT_SCOPES)}"'
        if token:
            challenge += ', error="invalid_token"'
        raise HTTPException(status_code=401, detail="invalid agent token", headers={"WWW-Authenticate": challenge})
    grants.require_switch_off(db, "agents")  # operator kill switch: refuse every BYO agent call
    return p


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)


class TokenIn(BaseModel):
    scopes: list[str]
    expires_in_days: int = 90
    label: str = ""


def _agent_out(a: ByoAgent) -> dict[str, Any]:
    return {"id": a.id, "user_id": a.user_id, "name": a.name, "description": a.description, "status": a.status,
            "is_ai": True, "created_at": a.created_at, "revoked_at": a.revoked_at}


def _token_out(t: ByoToken) -> dict[str, Any]:
    return {"id": t.id, "agent_id": t.agent_id, "prefix": t.prefix, "label": t.label, "scopes": t.scopes, "expires_at": t.expires_at,
            "revoked_at": t.revoked_at, "last_used_at": t.last_used_at, "created_at": t.created_at}


@router.get("/scopes")
def scopes() -> dict:
    return {"scopes": list(service.SCOPES)}


@router.post("/agents", status_code=201)
def create_agent(body: AgentIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _agent_out(service.create_agent(db, p.user_id, body.name, body.description))


@router.get("/agents")
def list_agents(p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(ByoAgent).where(ByoAgent.owner_id == p.user_id).order_by(ByoAgent.created_at.desc())).scalars()
    return [_agent_out(a) for a in rows]


@router.delete("/agents/{agent_id}")
def revoke_agent(agent_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _agent_out(service.revoke_agent(db, p.user_id, agent_id))


@router.post("/agents/{agent_id}/tokens", status_code=201)
def create_token(agent_id: str, body: TokenIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    agent = service.get_owned(db, p.user_id, agent_id)
    tok, secret = service.issue_token(db, agent, body.scopes, body.expires_in_days, body.label)
    return {**_token_out(tok), "token": secret, "shown_once": True}


@router.get("/agents/{agent_id}/tokens")
def list_tokens(agent_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    service.get_owned(db, p.user_id, agent_id)
    return [_token_out(t) for t in db.execute(select(ByoToken).where(ByoToken.agent_id == agent_id).order_by(ByoToken.created_at.desc())).scalars()]


@router.delete("/tokens/{token_id}")
def revoke_token(token_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _token_out(service.revoke_token(db, p.user_id, token_id))


@router.get("/audit")
def audit_log(agent_id: str | None = None, limit: int = 100, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    stmt = select(ByoAudit).where(ByoAudit.owner_id == p.user_id)
    if agent_id:
        stmt = stmt.where(ByoAudit.agent_id == agent_id)
    rows = db.execute(stmt.order_by(ByoAudit.created_at.desc()).limit(max(1, min(limit, 500)))).scalars()
    return [{"id": r.id, "agent_id": r.agent_id, "action": r.action, "outcome": r.outcome, "detail": r.detail, "at": r.created_at} for r in rows]


def _my_approval(db: Session, owner_id: str, approval_id: str):
    from agora.modules.agents.models import Approval

    a = db.get(Approval, approval_id)
    mine = {x for (x,) in db.execute(select(ByoAgent.id).where(ByoAgent.owner_id == owner_id))}
    if a is None or a.owner_id != owner_id or a.agent_id not in mine:
        raise NotFound("approval not found")
    return a


@router.get("/approvals")
def approvals(status: str = "pending", p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    from agora.modules.agents.models import Approval

    mine = [x for (x,) in db.execute(select(ByoAgent.id).where(ByoAgent.owner_id == p.user_id))]
    if not mine:
        return []
    rows = db.execute(select(Approval).where(Approval.owner_id == p.user_id, Approval.agent_id.in_(mine), Approval.status == status)
                      .order_by(Approval.created_at.desc())).scalars()
    return [{"id": a.id, "agent_id": a.agent_id, "action": a.action, "payload": a.payload, "status": a.status} for a in rows]


@router.post("/approvals/{approval_id}/{decision}")
def decide(approval_id: str, decision: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    """Third-pass audit N5: the owner must have passed the age check. Every approval action (post, intro note,
    connect request, accept) is member tier; none is a paid action, so 18+ is not needed."""
    if decision not in ("approve", "reject"):
        raise NotFound("not found")
    _my_approval(db, p.user_id, approval_id)
    from agora.modules.agents import personal

    a = personal.decide(db, p.user_id, approval_id, decision == "approve")
    return {"id": a.id, "status": a.status}


@router.get("/handshakes")
def handshakes(p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    """My own side of each pre-screening my agents took part in (never the other owner's identity)."""
    mine = {a.id for a in db.execute(select(ByoAgent).where(ByoAgent.owner_id == p.user_id)).scalars()}
    out = []
    for t in db.execute(select(A2ATask).order_by(A2ATask.created_at.desc()).limit(200)).scalars():
        if t.initiator_agent_id in mine or t.target_agent_id in mine:
            me = t.initiator_agent_id if t.initiator_agent_id in mine else t.target_agent_id
            out.append({"id": t.id, "state": t.state, "my_agent_id": me, "turns": len(t.turns)})
    return out


# ---------------------------------------------------------------- per-group agent grants (humans only)

class GroupGrantIn(BaseModel):
    group_id: str = Field(min_length=1, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["read"])


@router.post("/agents/{agent_id}/group-grants", status_code=201)
def create_group_grant(agent_id: str, body: GroupGrantIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    """The owner lets ONE of their agents use ONE group they belong to. An agent can never grant itself."""
    return grants.grant_out(grants.create_grant(db, p.user_id, agent_id, body.group_id, body.scopes))


@router.get("/agents/{agent_id}/group-grants")
def list_group_grants(agent_id: str, include_revoked: bool = False, p: Principal = Depends(require_member_human),
                      db: Session = Depends(get_db)) -> list[dict]:
    return [grants.grant_out(g) for g in grants.list_for_agent(db, p.user_id, agent_id, include_revoked)]


@router.delete("/group-grants/{grant_id}")
def revoke_group_grant(grant_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return grants.grant_out(grants.owner_revoke(db, p.user_id, grant_id))


@router.get("/groups/{group_id}/agent-grants")
def group_agent_grants(group_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> list[dict]:
    """Group admins: every outside AI agent currently allowed into this group."""
    return grants.list_for_group(db, p.user_id, group_id)


@router.delete("/groups/{group_id}/agent-grants/{grant_id}")
def admin_revoke_grant(group_id: str, grant_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return grants.grant_out(grants.admin_revoke(db, p.user_id, group_id, grant_id))


# ---------------------------------------------------------------- MCP and A2A (agent-authenticated)

@router.post("/mcp")
async def mcp_endpoint(request: Request, p: AgentPrincipal = Depends(get_agent_principal), db: Session = Depends(get_db)) -> Response:
    import json
    import os

    origin = request.headers.get("origin")
    allowed = [o for o in os.environ.get("AGORA_MCP_ALLOWED_ORIGINS", "").split(",") if o]
    if origin and allowed and origin not in allowed:
        raise HTTPException(status_code=403, detail="origin not allowed")
    try:
        body = json.loads(await request.body())
    except ValueError:
        return Response(json.dumps(mcp._err(None, mcp.PARSE_ERROR, "parse error")), media_type="application/json")
    result = mcp.handle(db, p, body)
    if result is None:
        return Response(status_code=202)
    return Response(json.dumps(result, default=str), media_type="application/json")


@router.get("/mcp")
def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})  # no server-initiated SSE stream


@router.get("/a2a/{agent_id}/agent-card.json")
def agent_card(agent_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    a = db.get(ByoAgent, agent_id)
    if a is None or a.status != "active":
        raise NotFound("agent not found")
    return a2a.agent_card(a, str(request.base_url))


@router.post("/a2a/{agent_id}")
async def a2a_endpoint(agent_id: str, request: Request, p: AgentPrincipal = Depends(get_agent_principal), db: Session = Depends(get_db)) -> Response:
    import json

    try:
        body = json.loads(await request.body())
    except ValueError:
        return Response(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}), media_type="application/json")
    return Response(json.dumps(a2a.handle(db, p, agent_id, body), default=str), media_type="application/json")


from .oauth_router import oauth_router  # after the routes above so both share the /byoagent prefix

router.include_router(oauth_router)
