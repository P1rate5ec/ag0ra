"""Routes for "Connect your AI" (OAuth 2.1 for MCP clients) and the member's setup page. Included by router.py,
so every path here sits under /v1/byoagent. See oauth.py for the flow and README.md for the proxy mapping."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_human, require_member_human
from agora.core.db import get_db

from . import oauth, plans, service
from .oauth import OAuthError

oauth_router = APIRouter()
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _oauth_error(e: OAuthError) -> JSONResponse:
    body: dict[str, Any] = {"error": e.error}
    if e.description:
        body["error_description"] = e.description
    status = e.status if e.status in (400, 401, 404) else 400
    return JSONResponse(body, status_code=status, headers=NO_STORE)


async def _form(request: Request) -> dict[str, str]:
    raw = (await request.body())[:16_384].decode("utf-8", "replace")
    ctype = request.headers.get("content-type", "")
    if "json" in ctype:  # tolerated for clients that send JSON
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    return dict(parse_qsl(raw, keep_blank_values=True))


# ---------------------------------------------------------------- discovery

@oauth_router.get("/oauth/protected-resource")
@oauth_router.get("/.well-known/oauth-protected-resource")
@oauth_router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource() -> JSONResponse:
    return JSONResponse(oauth.protected_resource_metadata(), headers={"Cache-Control": "public, max-age=3600"})


@oauth_router.get("/oauth/.well-known/oauth-authorization-server")
@oauth_router.get("/oauth/.well-known/openid-configuration")
@oauth_router.get("/oauth/metadata")
def authorization_server() -> JSONResponse:
    return JSONResponse(oauth.server_metadata(), headers={"Cache-Control": "public, max-age=3600"})


# ---------------------------------------------------------------- OAuth endpoints (called by the AI app)

@oauth_router.post("/oauth/register", status_code=201)
async def register(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    try:
        body = json.loads((await request.body())[:16_384] or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _oauth_error(OAuthError("invalid_client_metadata", "expected a JSON object"))
    try:
        c = oauth.register_client(db, body)
    except OAuthError as e:
        return _oauth_error(e)
    return JSONResponse({"client_id": c.client_id, "client_id_issued_at": int(c.created_at.timestamp()), "client_name": c.client_name,
                         "redirect_uris": c.redirect_uris, "grant_types": ["authorization_code", "refresh_token"],
                         "response_types": ["code"], "token_endpoint_auth_method": "none"}, status_code=201, headers=NO_STORE)


@oauth_router.get("/oauth/authorize")
def authorize(request: Request, db: Session = Depends(get_db)) -> Response:
    q = {k: v for k, v in request.query_params.items()}
    try:
        _, req = oauth.start_authorization(db, q)
    except OAuthError as e:
        if e.status == 302:
            return RedirectResponse(e.redirect, status_code=302)  # type: ignore[attr-defined]
        return _oauth_error(e)
    return RedirectResponse(oauth.consent_url(req), status_code=302)


@oauth_router.post("/oauth/token")
async def token(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    form = await _form(request)
    grant = form.get("grant_type")
    try:
        if grant == "authorization_code":
            out = oauth.exchange_code(db, form)
        elif grant == "refresh_token":
            out = oauth.refresh(db, form)
        else:
            raise OAuthError("unsupported_grant_type", "use authorization_code or refresh_token")
    except OAuthError as e:
        # returned, not raised: get_db still commits, so "code used" and "family revoked" stick
        return _oauth_error(e)
    return JSONResponse(out, headers=NO_STORE)


@oauth_router.post("/oauth/revoke")
async def revoke(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await _form(request)
    oauth.revoke(db, form.get("token", ""))
    return Response(status_code=200, headers=NO_STORE)


# ---------------------------------------------------------------- consent screen (called by Agora's web app)

class ApproveIn(BaseModel):
    scopes: list[str] | None = None


@oauth_router.get("/oauth/requests/{request_id}")
def get_request(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Any:
    try:
        return oauth.describe(db, oauth.pending_request(db, request_id), p.user_id)
    except OAuthError as e:
        return _oauth_error(e)


@oauth_router.post("/oauth/requests/{request_id}/approve")
def approve(request_id: str, body: ApproveIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> Any:
    try:
        return {"redirect_to": oauth.approve(db, p.user_id, request_id, body.scopes)}
    except OAuthError as e:
        return _oauth_error(e)


@oauth_router.post("/oauth/requests/{request_id}/deny")
def deny(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Any:
    try:
        return {"redirect_to": oauth.deny(db, request_id)}
    except OAuthError as e:
        return _oauth_error(e)


# ---------------------------------------------------------------- the member's "Connect your AI" page

@oauth_router.get("/setup")
def setup() -> dict:
    """Everything the web page needs to show: the one URL to paste, and the permissions an app asks for by default."""
    return {"mcp_url": oauth.mcp_url(), "free_for_individuals": True,
            "scopes": [{"scope": s, "text": service.SCOPE_TEXT[s], "default": s in service.DEFAULT_SCOPES} for s in service.SCOPES]}


@oauth_router.get("/connections")
def connections(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return oauth.connections(db, p.user_id)


@oauth_router.delete("/connections/{grant_id}")
def disconnect(grant_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    """"Disconnect app": the owner withdraws consent; every token the app holds stops working at once."""
    from . import revocation

    g = revocation.disconnect_app(db, p.user_id, grant_id)
    return {"grant_id": g.id, "revoked_at": g.revoked_at}


@oauth_router.get("/usage")
def usage(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    plan = plans.limits_for(db, p.user_id)
    return {**plans.usage_summary(db, p.user_id), "limits": {k: v for k, v in plan.items() if k not in ("metered",)}}
