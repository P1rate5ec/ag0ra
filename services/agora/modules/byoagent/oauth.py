""""Connect your AI": a small OAuth 2.1 authorization server so a member can add Agora to Claude, ChatGPT, an IDE or any
MCP client by pasting one URL and approving on Agora's own consent screen. No token copying.

Follows the MCP authorization spec (revision 2025-11-25): protected resource metadata (RFC 9728), authorization server
metadata (RFC 8414), PKCE S256 only, resource indicators (RFC 8707), public clients only, Client ID Metadata Documents
and Dynamic Client Registration (RFC 7591), refresh-token rotation with reuse detection, revocation (RFC 7009).

Access tokens are ordinary `agt_` tokens (1 hour) for an agent identity that is created per member and AI app, so the
existing scopes, limits, audit and revoke all apply unchanged.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from datetime import timedelta
from ipaddress import ip_address
from urllib.parse import urlencode, urlparse

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.models import User

from . import cimd, service
from .consent_checks import clean_client_name, impersonates_agora, warnings_for
from .models import ByoAgent, ByoToken, OAuthClient, OAuthGrant, OAuthRefresh, OAuthRequest
from .oauth_grants import _bump, current_grant, revoke_family, revoke_grant, revoke_grant_tokens  # noqa: F401

REQUEST_TTL = timedelta(minutes=10)
CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=60)
CIMD_CACHE = timedelta(hours=24)
EXTRA_SCOPES = ("offline_access",)  # accepted and ignored: refresh tokens are always issued


class OAuthError(Exception):
    def __init__(self, error: str, description: str = "", status: int = 400) -> None:
        super().__init__(description or error)
        self.error, self.description, self.status = error, description, status


# ---------------------------------------------------------------- URLs (override with env when behind the proxy)

def _base() -> str:
    return get_settings().public_base_url.rstrip("/")


def mcp_url() -> str:
    return os.environ.get("AGORA_MCP_PUBLIC_URL", "").rstrip("/") or f"{_base()}/v1/byoagent/mcp"


def issuer() -> str:
    return os.environ.get("AGORA_OAUTH_ISSUER", "").rstrip("/") or f"{_base()}/v1/byoagent/oauth"


def resource_metadata_url() -> str:
    return f"{_base()}/v1/byoagent/oauth/protected-resource"


def web_url() -> str:
    """Where the consent screen lives. AGORA_WEB_URL wins; else api.<domain> becomes app.<domain> (infra/caddy layout)."""
    env = os.environ.get("AGORA_WEB_URL", "").rstrip("/")
    if env:
        return env
    u = urlparse(_base())
    if u.hostname and u.hostname.startswith("api."):
        return f"{u.scheme}://app.{u.hostname[4:]}" + (f":{u.port}" if u.port else "")
    return "http://localhost:3000"


def accepted_resources() -> set[str]:
    return {mcp_url(), f"{_base()}/v1/byoagent/mcp"}


def protected_resource_metadata() -> dict:
    return {"resource": mcp_url(), "authorization_servers": [issuer()], "scopes_supported": list(service.DEFAULT_SCOPES),
            "bearer_methods_supported": ["header"], "resource_name": "Agora",
            "resource_documentation": f"{web_url()}/connect-ai"}


def server_metadata() -> dict:
    iss = issuer()
    return {"issuer": iss, "authorization_endpoint": f"{iss}/authorize", "token_endpoint": f"{iss}/token",
            "registration_endpoint": f"{iss}/register", "revocation_endpoint": f"{iss}/revoke",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(service.SCOPES) + list(EXTRA_SCOPES),
            "client_id_metadata_document_supported": True, "authorization_response_iss_parameter_supported": True,
            "service_documentation": f"{web_url()}/connect-ai"}


# ---------------------------------------------------------------- clients

def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return bool(host) and ip_address(host).is_loopback  # type: ignore[arg-type]
    except ValueError:
        return False


def valid_redirect(uri: str) -> bool:
    u = urlparse(uri)
    if u.fragment or not u.hostname:
        return False
    return u.scheme == "https" or (u.scheme == "http" and _is_loopback(u.hostname))


def redirect_matches(registered: list[str], uri: str) -> bool:
    """Exact match, except loopback redirects (native apps such as Claude Code) match on any port (RFC 8252 7.3)."""
    if uri in registered:
        return True
    u = urlparse(uri)
    if u.scheme != "http" or not _is_loopback(u.hostname):
        return False
    for r in registered:
        ru = urlparse(r)
        if ru.scheme == "http" and ru.hostname == u.hostname and ru.path == u.path and ru.query == u.query:
            return True
    return False


def register_client(db: Session, body: dict) -> OAuthClient:
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > 10 or not all(isinstance(x, str) and valid_redirect(x) for x in uris):
        raise OAuthError("invalid_redirect_uri", "redirect_uris must be https or loopback http URLs")
    if body.get("token_endpoint_auth_method", "none") != "none":
        raise OAuthError("invalid_client_metadata", "only public clients (token_endpoint_auth_method none) are supported")
    grants = body.get("grant_types") or ["authorization_code"]
    if not isinstance(grants, list) or not set(grants) <= {"authorization_code", "refresh_token"}:
        raise OAuthError("invalid_client_metadata", "grant_types must be authorization_code and/or refresh_token")
    name = clean_client_name(body.get("client_name"))
    if impersonates_agora(name):
        raise OAuthError("invalid_client_metadata", "client_name may not use the name Agora")
    c = OAuthClient(client_id="cli_" + secrets.token_urlsafe(18), kind="dcr", client_name=name,
                    client_uri=str(body.get("client_uri") or "")[:500], redirect_uris=uris)
    db.add(c)
    db.flush()
    return c


def resolve_client(db: Session, client_id: str) -> OAuthClient | None:
    # True when this is the request's first DB use: then only our own SELECT is in the transaction and rolling it back
    # (to release the connection during the remote fetch) loses nothing. Checked BEFORE the SELECT, which autoflushes.
    first_use = not db.in_transaction() and not (db.new or db.dirty or db.deleted)
    row = db.execute(select(OAuthClient).where(OAuthClient.client_id == client_id)).scalar_one_or_none()
    if row is not None and row.kind == "dcr":
        return row
    if not cimd.is_cimd_client_id(client_id):
        return None
    fresh = row is not None and row.fetched_at is not None and service._aware(row.fetched_at) > utcnow() - CIMD_CACHE
    if fresh:
        return row
    # Release the pooled DB connection before the (up to 10 s) remote fetch so slow metadata hosts cannot pin the pool.
    # Its only caller, the unauthenticated /authorize, calls this first; otherwise keep the transaction (still bounded).
    if first_use:
        db.rollback()
    doc = cimd.fetch(client_id)  # may raise cimd.Busy
    if doc is None:
        return None
    row = db.execute(select(OAuthClient).where(OAuthClient.client_id == client_id)).scalar_one_or_none()
    if row is None:
        row = OAuthClient(client_id=client_id, kind="cimd")
        db.add(row)
    name = clean_client_name(doc.get("client_name"))
    row.client_name = (urlparse(client_id).hostname or "") if not name or impersonates_agora(name) else name
    row.client_uri = str(doc.get("client_uri") or "")[:500]
    row.redirect_uris = [u for u in doc["redirect_uris"] if valid_redirect(u)][:10]
    row.fetched_at = utcnow()
    db.flush()
    return row


def display_name(c: OAuthClient) -> str:
    return c.client_name or urlparse(c.client_id).hostname or "an AI app"


# ---------------------------------------------------------------- authorize -> consent -> code

def start_authorization(db: Session, q: dict[str, str]) -> tuple[OAuthClient, OAuthRequest]:
    """Validate an /authorize request. Raises OAuthError with status 400 for errors that must not redirect
    (bad client or redirect_uri), and returns errors that may redirect as OAuthError with status 302."""
    try:
        client = resolve_client(db, q.get("client_id", ""))
    except cimd.Busy:
        raise OAuthError("temporarily_unavailable", "the authorization server is busy; try again shortly") from None
    if client is None:
        raise OAuthError("invalid_client", "unknown client_id")
    redirect = q.get("redirect_uri") or (client.redirect_uris[0] if len(client.redirect_uris) == 1 else "")
    if not redirect or not redirect_matches(client.redirect_uris, redirect):
        raise OAuthError("invalid_request", "redirect_uri is not registered for this client")
    req = OAuthRequest(client_id=client.client_id, redirect_uri=redirect, state=q.get("state", "")[:500],
                       code_challenge="", expires_at=utcnow() + REQUEST_TTL)

    def bounce(error: str, desc: str) -> OAuthError:
        e = OAuthError(error, desc, 302)
        e.redirect = error_redirect(req, error, desc)  # type: ignore[attr-defined]
        return e

    if q.get("response_type") != "code":
        raise bounce("unsupported_response_type", "response_type must be code")
    if q.get("code_challenge_method") != "S256" or not 43 <= len(q.get("code_challenge", "")) <= 128:
        raise bounce("invalid_request", "PKCE with code_challenge_method S256 is required")
    resource = q.get("resource", "").rstrip("/")
    if resource and resource not in accepted_resources():
        raise bounce("invalid_target", "resource is not this MCP server")
    asked = [s for s in q.get("scope", "").split() if s]
    scopes = [s for s in asked if s in service.SCOPES] or list(service.DEFAULT_SCOPES)
    req.code_challenge, req.resource, req.scopes = q["code_challenge"], resource, sorted(set(scopes))
    db.add(req)
    db.flush()
    return client, req


def error_redirect(req: OAuthRequest, error: str, desc: str = "") -> str:
    params = {"error": error, "iss": issuer()}
    if desc:
        params["error_description"] = desc
    if req.state:
        params["state"] = req.state
    sep = "&" if "?" in req.redirect_uri else "?"
    return f"{req.redirect_uri}{sep}{urlencode(params)}"


def consent_url(req: OAuthRequest) -> str:
    return f"{web_url()}/connect-ai/authorize?{urlencode({'request': req.id})}"


def pending_request(db: Session, request_id: str) -> OAuthRequest:
    req = db.get(OAuthRequest, request_id)
    if req is None or req.status != "pending" or service._aware(req.expires_at) <= utcnow():
        raise OAuthError("invalid_request", "this sign-in request has expired; start again from your AI app", 404)
    return req


def describe(db: Session, req: OAuthRequest, owner_id: str | None = None) -> dict:
    """The consent screen's facts: the app's real identity (verified domain or self-registered), where the member is
    sent back to, every requested permission, and warnings. Never auto-approved: the member always decides."""
    client = db.execute(select(OAuthClient).where(OAuthClient.client_id == req.client_id)).scalar_one()
    host = urlparse(req.redirect_uri).hostname or ""
    return {"request_id": req.id, "client_name": display_name(client), "client_id": client.client_id,
            "client_kind": client.kind, "client_host": urlparse(client.client_id).hostname if client.kind == "cimd" else None,
            "verified": client.kind == "cimd", "warnings": warnings_for(db, client, host, owner_id),
            "redirect_host": host, "redirect_uri": req.redirect_uri, "loopback": _is_loopback(host),
            "scopes": [{"scope": s, "text": service.SCOPE_TEXT[s], "default": s in service.DEFAULT_SCOPES} for s in req.scopes],
            "optional_scopes": [{"scope": s, "text": service.SCOPE_TEXT[s]} for s in service.SCOPES if s not in req.scopes],
            "expires_at": req.expires_at}


def approve(db: Session, owner_id: str, request_id: str, scopes: list[str] | None) -> str:
    """Member approved: create or reuse the agent identity for (member, app), issue a one-time code, return the redirect."""
    req = pending_request(db, request_id)
    allowed = sorted(set(scopes if scopes is not None else req.scopes) & set(service.SCOPES))
    if not allowed:
        raise OAuthError("invalid_scope", "choose at least one permission")
    client = db.execute(select(OAuthClient).where(OAuthClient.client_id == req.client_id)).scalar_one()
    grant = db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner_id, OAuthGrant.client_id == client.client_id)).scalar_one_or_none()
    agent = db.get(ByoAgent, grant.agent_id) if grant else None
    old_agent = grant.agent_id if grant else None
    if agent is None or agent.status != "active":
        agent = service.create_agent(db, owner_id, display_name(client)[:100], f"Connected through {display_name(client)}")
        if grant is None:
            grant = OAuthGrant(owner_id=owner_id, client_id=client.client_id, agent_id=agent.id)
            db.add(grant)
        grant.agent_id = agent.id
    if grant.revoked_at is not None or sorted(grant.scopes or []) != allowed or grant.agent_id != old_agent:
        # Scopes changed (or a revoked grant was renewed): bump the version so every token issued under the old consent
        # stops working at once, and revoke them outright so nothing keeps the old privilege.
        _bump(db, grant)
        grant.revoked_at = None
    grant.scopes = allowed
    code = "code_" + secrets.token_urlsafe(32)
    req.status, req.owner_id, req.agent_id, req.granted = "approved", owner_id, agent.id, allowed
    req.code_hash, req.expires_at = service._hash(code), utcnow() + CODE_TTL
    db.flush()
    service.audit(db, agent.id, owner_id, "oauth.approved", detail={"client": client.client_id[:200], "scopes": allowed})
    sep = "&" if "?" in req.redirect_uri else "?"
    params = {"code": code, "iss": issuer()}
    if req.state:
        params["state"] = req.state
    return f"{req.redirect_uri}{sep}{urlencode(params)}"


def deny(db: Session, request_id: str) -> str:
    req = pending_request(db, request_id)
    req.status = "denied"
    db.flush()
    return error_redirect(req, "access_denied", "the member declined")


# ---------------------------------------------------------------- token endpoint

def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not 43 <= len(verifier) <= 128:
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return secrets.compare_digest(digest, challenge)


def _issue(db: Session, agent: ByoAgent, grant: OAuthGrant, scopes: list[str], family: str | None = None) -> dict:
    if agent.status != "active":
        raise OAuthError("invalid_grant", "this connection was revoked")
    scopes = sorted(set(scopes) & set(grant.scopes or []))  # never more than the member currently allows
    if not scopes:
        raise OAuthError("invalid_grant", "the member no longer allows any of these permissions; sign in again")
    tok, access = service.issue_token(db, agent, scopes, 1, label=f"oauth:{grant.client_id[:80]}")
    tok.expires_at = utcnow() + ACCESS_TTL
    tok.oauth_grant_id, tok.oauth_grant_version = grant.id, grant.version
    refresh = "rft_" + secrets.token_urlsafe(32)
    family = family or secrets.token_hex(16)
    db.add(OAuthRefresh(token_hash=service._hash(refresh), family_id=family, client_id=grant.client_id,
                        agent_id=agent.id, owner_id=agent.owner_id, scopes=scopes, access_token_id=tok.id,
                        grant_id=grant.id, grant_version=grant.version, expires_at=utcnow() + REFRESH_TTL))
    db.flush()
    return {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": refresh, "scope": " ".join(scopes), "_family": family}


def exchange_code(db: Session, form: dict[str, str]) -> dict:
    code, client_id = form.get("code", ""), form.get("client_id", "")
    if not code:
        raise OAuthError("invalid_grant", "code is invalid, used or expired")
    code_hash = service._hash(code)
    # Consume first, atomically: exactly one concurrent exchange can flip approved -> used (row lock on Postgres,
    # write lock on SQLite); every other one sees rowcount 0. Single use whatever happens next.
    won = db.execute(update(OAuthRequest).where(OAuthRequest.code_hash == code_hash, OAuthRequest.status == "approved")
                     .values(status="used").execution_options(synchronize_session=False)).rowcount == 1
    req = db.execute(select(OAuthRequest).where(OAuthRequest.code_hash == code_hash)
                     .execution_options(populate_existing=True)).scalar_one_or_none()
    if not won:
        if req is not None and req.status == "used" and req.family_id:
            revoke_family(db, req.family_id)  # RFC 6749 4.1.2: a replayed code revokes what it issued
        raise OAuthError("invalid_grant", "code is invalid, used or expired")
    assert req is not None
    if service._aware(req.expires_at) <= utcnow():
        raise OAuthError("invalid_grant", "code is invalid, used or expired")
    if client_id != req.client_id:
        raise OAuthError("invalid_grant", "code was issued to another client")
    if form.get("redirect_uri") and form["redirect_uri"] != req.redirect_uri:
        raise OAuthError("invalid_grant", "redirect_uri does not match")
    if not _pkce_ok(form.get("code_verifier", ""), req.code_challenge):
        raise OAuthError("invalid_grant", "PKCE verification failed")
    resource = form.get("resource", "").rstrip("/")
    if resource and resource not in accepted_resources():
        raise OAuthError("invalid_target", "resource is not this MCP server")
    agent = db.get(ByoAgent, req.agent_id or "")
    grant = current_grant(db, None, req.owner_id or "", req.client_id, req.agent_id or "", None)
    if agent is None or grant is None:
        raise OAuthError("invalid_grant", "connection not found")
    out = _issue(db, agent, grant, list(req.granted))
    req.family_id = out.pop("_family")
    db.flush()
    return out


def refresh(db: Session, form: dict[str, str]) -> dict:
    token, client_id = form.get("refresh_token", ""), form.get("client_id", "")
    row = db.execute(select(OAuthRefresh).where(OAuthRefresh.token_hash == service._hash(token))).scalar_one_or_none() if token else None
    if row is None or row.client_id != client_id or row.revoked_at is not None or service._aware(row.expires_at) <= utcnow():
        raise OAuthError("invalid_grant", "refresh token is invalid or expired")
    # Rotate atomically: only the request whose UPDATE matches (still unused, unrevoked) may continue. A loser is a
    # replay of a rotated token (or a race with one): assume theft and end the whole family.
    won = db.execute(update(OAuthRefresh).where(OAuthRefresh.id == row.id, OAuthRefresh.used_at.is_(None),
                                                OAuthRefresh.revoked_at.is_(None))
                     .values(used_at=utcnow()).execution_options(synchronize_session=False)).rowcount == 1
    if not won:
        revoke_family(db, row.family_id)
        raise OAuthError("invalid_grant", "refresh token was already used; sign in again")
    db.refresh(row)
    agent = db.get(ByoAgent, row.agent_id)
    owner = db.get(User, row.owner_id)
    if agent is None or owner is None or owner.status != "active":  # audit N17: no refresh for inactive owners
        revoke_family(db, row.family_id)
        raise OAuthError("invalid_grant", "connection not found")
    grant = current_grant(db, row.grant_id, row.owner_id, row.client_id, row.agent_id, row.grant_version)
    if grant is None:  # consent was reduced or withdrawn since this token was issued
        revoke_family(db, row.family_id)
        raise OAuthError("invalid_grant", "the member changed or withdrew this connection; sign in again")
    asked = form.get("scope", "").split()
    scopes = [s for s in row.scopes if not asked or s in asked]
    out = _issue(db, agent, grant, scopes or list(row.scopes), family=row.family_id)
    out.pop("_family")
    return out


def revoke(db: Session, token: str) -> None:
    """RFC 7009: always succeeds from the caller's view."""
    if token.startswith("rft_"):
        row = db.execute(select(OAuthRefresh).where(OAuthRefresh.token_hash == service._hash(token))).scalar_one_or_none()
        if row is not None:
            revoke_family(db, row.family_id)
    elif token.startswith(service.TOKEN_PREFIX):
        t = db.execute(select(ByoToken).where(ByoToken.token_hash == service._hash(token))).scalar_one_or_none()
        if t is not None and t.revoked_at is None:
            t.revoked_at = utcnow()
            db.flush()


def connections(db: Session, owner_id: str) -> list[dict]:
    out = []
    for g in db.execute(select(OAuthGrant).where(OAuthGrant.owner_id == owner_id).order_by(OAuthGrant.created_at.desc())).scalars():
        agent = db.get(ByoAgent, g.agent_id)
        client = db.execute(select(OAuthClient).where(OAuthClient.client_id == g.client_id)).scalar_one_or_none()
        if agent is None or agent.status != "active":
            continue
        last = db.execute(select(ByoToken.last_used_at).where(ByoToken.agent_id == agent.id, ByoToken.last_used_at.is_not(None))
                          .order_by(ByoToken.last_used_at.desc()).limit(1)).scalar_one_or_none()
        out.append({"grant_id": g.id, "agent_id": agent.id, "app": display_name(client) if client else agent.name, "scopes": g.scopes,
                    "connected_at": g.created_at, "last_used_at": last})
    return out
