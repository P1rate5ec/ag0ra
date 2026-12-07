"""Authentication: Keycloak-issued OIDC access tokens (ORCID, Google, Apple and email sign-in live in Keycloak).

`get_principal` is the dependency every protected route uses. A first-seen token creates the User row
and publishes `user.created`, which the account module uses to provision Zulip and Mastodon accounts.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import events
from .config import get_settings
from .db import get_db, session_factory
from .models import User

log = logging.getLogger("agora.auth")


@dataclass
class Principal:
    user_id: str
    roles: set[str] = field(default_factory=set)
    is_agent: bool = False

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    @property
    def is_moderator(self) -> bool:
        return bool({"admin", "moderator"} & self.roles)


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    s = get_settings()
    url = s.oidc_jwks_url or f"{s.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"
    return jwt.PyJWKClient(url, cache_keys=True)


def decode_token(token: str) -> dict:
    s = get_settings()
    key = _jwks_client().get_signing_key_from_jwt(token).key
    return jwt.decode(token, key, algorithms=["RS256", "ES256"], audience=s.oidc_audience, issuer=s.oidc_issuer)


def _unauthorized(why: str) -> HTTPException:
    return HTTPException(status_code=401, detail=why, headers={"WWW-Authenticate": "Bearer"})


def first_seen_user(db: Session, claims: dict) -> User:
    """Create the User row for a token seen for the first time. A client's first requests after sign-in often arrive
    in parallel (docs/DEFECTS.md LIVE-050): the loser of the insert race reads the winner's row instead of failing."""
    user = User(
        keycloak_sub=claims["sub"],
        email=claims.get("email"),
        display_name=claims.get("name") or claims.get("preferred_username") or "",
        orcid=claims.get("orcid"),
    )
    try:
        with db.begin_nested():
            db.add(user)
            db.flush()
    except IntegrityError:
        existing = db.execute(select(User).where(User.keycloak_sub == claims["sub"])).scalar_one_or_none()
        if existing is None:
            raise
        return existing
    events.publish(db, "user.created", {"user_id": user.id})
    return user


def get_principal(authorization: str | None = Header(default=None), db: Session = Depends(get_db),
                  request: Request = None) -> Principal:  # type: ignore[assignment]
    return _principal(authorization, db, allow_banned=False, request=request)


def get_principal_allow_banned(authorization: str | None = Header(default=None), db: Session = Depends(get_db),
                               request: Request = None) -> Principal:  # type: ignore[assignment]
    """Like `get_principal` but also admits banned users (never deleted ones). Use ONLY on routes a banned person
    must reach, such as moderation appeals. `Principal.roles` gets "banned" so the route can tell."""
    return _principal(authorization, db, allow_banned=True, request=request)


def _tripwire(token: str, request: Request | None) -> None:
    """A rejected token might be a honeytoken (decoy credential): if so the tripwire module records the hit and
    alerts. Runs only on the rejection path, does nothing for tokens not shaped like a decoy (no DB work), and
    uses its own session so the record survives the 401's rollback. No-op when the module is missing."""
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return
    if not tw.looks_like_decoy(token):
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


# A deactivated member (or one whose deletion is scheduled) may sign in only to see their account and come back.
DEACTIVATED_ROUTES = {("GET", "/v1/account/me"), ("POST", "/v1/account/reactivate"),
                      ("POST", "/v1/account/me/cancel-deletion")}


def _deactivated_may(request: Request | None) -> bool:
    if request is None:
        return False
    path = request.url.path.rstrip("/")  # endswith: tolerate a proxy root path in front of /v1
    return any(request.method == m and path.endswith(p) for m, p in DEACTIVATED_ROUTES)


def _principal(authorization: str | None, db: Session, allow_banned: bool, request: Request | None = None) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized("missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    s = get_settings()

    if token.startswith("dev:"):
        if not s.dev_auth or s.env == "production":
            raise _unauthorized("dev tokens are disabled")
        parts = token.split(":")
        user = db.get(User, parts[1])
        if user is None:
            raise _unauthorized("unknown dev user")
        roles = set(parts[2].split(",")) if len(parts) > 2 and parts[2] else set()
    else:
        try:
            claims = decode_token(token)
        except Exception as exc:
            _tripwire(token, request)
            raise _unauthorized("invalid token") from exc
        user = db.execute(select(User).where(User.keycloak_sub == claims["sub"])).scalar_one_or_none()
        if user is None:
            user = first_seen_user(db, claims)
        roles = set(claims.get("realm_access", {}).get("roles", []))

    if user.status == "deleted" or (user.status == "banned" and not allow_banned):
        raise HTTPException(status_code=403, detail=f"account {user.status}")
    if user.status == "deactivated" and not _deactivated_may(request):
        raise HTTPException(status_code=403, detail="account deactivated")
    if user.status == "banned":
        roles.discard("admin")
        roles.discard("moderator")
        roles.add("banned")
    if user.is_admin and user.status != "banned":
        roles.add("admin")
    return Principal(user_id=user.id, roles=roles, is_agent=user.is_agent)


def require_admin(p: Principal = Depends(get_principal)) -> Principal:
    if not p.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    return p


def require_moderator(p: Principal = Depends(get_principal)) -> Principal:
    if not p.is_moderator:
        raise HTTPException(status_code=403, detail="moderators only")
    return p


def require_human(p: Principal = Depends(get_principal)) -> Principal:
    """For actions an AI agent may never take on its own (connect requests, accepting, payments, votes)."""
    if p.is_agent:
        raise HTTPException(status_code=403, detail="AI agents cannot do this; a human must approve")
    return p


AGE_CHECK_DETAIL = "finish the age check first (POST /v1/account/confirm-age)"
ADULT_ONLY_DETAIL = "this feature is for members 18 or older"


def require_member_human(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Principal:
    """Human who passed the sign-up age check (13 or older). Use on member actions that contact other people or
    join something (connect requests, groups, posts, DMs, help requests)."""
    user = db.get(User, p.user_id)
    if user is None or not (user.age_checked or user.adult_confirmed):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    return p


def require_adult_human(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Principal:
    """Human who is 18 or older. Only for paid, payment, escrow, contract and payout actions (minors cannot easily
    enter binding agreements; decided by the founder 2026-12-06). Everything else uses require_member_human."""
    user = db.get(User, p.user_id)
    if user is None or not (user.age_checked or user.adult_confirmed):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    if not user.adult_confirmed:
        raise HTTPException(status_code=403, detail=ADULT_ONLY_DETAIL)
    return p
