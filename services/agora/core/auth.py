"""Authentication: Keycloak-issued OIDC access tokens (ORCID, Google, Apple and email sign-in live in Keycloak).

`get_principal` is the dependency every protected route uses. A first-seen token creates the User row
and publishes `user.created`, which the account module uses to provision Zulip and Mastodon accounts.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import events
from .config import Settings, get_settings
from .db import get_db, session_factory
from .models import User

log = logging.getLogger("agora.auth")


@dataclass
class Principal:
    user_id: str
    roles: set[str] = field(default_factory=set)
    is_agent: bool = False
    # When the person last typed their credentials (token `auth_time`, else `iat`); None when unknown. Used by
    # `require_recent_auth` for export, immediate deletion and key replacement (third-pass audit N16).
    auth_time: datetime | None = None

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    @property
    def is_moderator(self) -> bool:
        return bool({"admin", "moderator"} & self.roles)


JWT_ALGORITHMS = ("RS256", "ES256")
MAX_TOKEN_CHARS = 8192
JWKS_FAILURE_SECONDS = 30.0  # after a failed JWKS fetch, reject at once for this long instead of refetching
_B64URL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
_jwks_lock = threading.Lock()
_jwks_down_until = 0.0


class MalformedToken(ValueError):
    """The bearer token is not a JWT Agora could ever accept (rejected before any key lookup)."""


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    s = get_settings()
    url = s.oidc_jwks_url or f"{s.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"
    return jwt.PyJWKClient(url, cache_keys=True, timeout=5)


def precheck_jwt(token: str) -> dict:
    """Audit H6: cheap structural checks so junk tokens never reach the JWKS client. Returns the JWT header.
    Requires 3 non-empty base64url segments, a JSON header with an accepted `alg` and a string `kid`."""
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise MalformedToken("bad length")
    parts = token.split(".")
    if len(parts) != 3 or not all(parts) or any(set(p) - _B64URL for p in parts):
        raise MalformedToken("not three base64url segments")
    try:
        header = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MalformedToken("bad header") from exc
    if not isinstance(header, dict) or header.get("alg") not in JWT_ALGORITHMS:
        raise MalformedToken("bad alg")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid or len(kid) > 256:
        raise MalformedToken("missing kid")
    return header


def _signing_key(token: str) -> object:
    global _jwks_down_until
    if time.monotonic() < _jwks_down_until:
        raise jwt.PyJWKClientConnectionError("JWKS unavailable (cached failure)")
    try:
        return _jwks_client().get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError:
        with _jwks_lock:
            _jwks_down_until = time.monotonic() + JWKS_FAILURE_SECONDS
        raise


def decode_token(token: str) -> dict:
    s = get_settings()
    precheck_jwt(token)
    key = _signing_key(token)
    return jwt.decode(token, key, algorithms=list(JWT_ALGORITHMS), audience=s.oidc_audience, issuer=s.oidc_issuer)


# ---- dev tokens (audit M5) ------------------------------------------------------------------------------------
DEV_ENVS = ("dev", "test")
_LOCAL_NAMES = ("localhost", "127.0.0.1", "::1")


def _host_is_local(host: str | None) -> bool:
    host = (host or "").strip().strip("[]").lower()
    if host in _LOCAL_NAMES or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def url_is_local(url: str) -> bool:
    return _host_is_local(urlsplit(url).hostname)


def dev_auth_problems(s: Settings) -> list[str]:
    """Startup refusal: dev tokens ("Bearer dev:<user_id>") need no password, so they may only exist on a machine
    that is not reachable as a public site. `create_app` refuses to start with these problems."""
    if s.dev_auth and not url_is_local(s.public_base_url):
        return [(f"AGORA_DEV_AUTH is on but AGORA_PUBLIC_BASE_URL ({s.public_base_url}) is not a local address: "
                 "dev tokens are only for a developer's own machine")]
    return []


def dev_auth_allowed(request: Request | None) -> bool:
    """Dev tokens work only when AGORA_DEV_AUTH is on, AGORA_ENV is dev or test, AND either the public base URL is
    local or the request comes from a loopback address (Starlette's TestClient reports the host "testclient",
    accepted only with AGORA_ENV=test)."""
    s = get_settings()
    if not s.dev_auth or s.env not in DEV_ENVS:
        return False
    if url_is_local(s.public_base_url):
        return True
    host = request.client.host if request is not None and request.client else None
    return _host_is_local(host) or (s.env == "test" and host == "testclient")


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


# Third-pass audit N5 (one front door): a human who has not passed the sign-up age check (never checked, an old bare
# "adult" claim cleared by migration c4e8a1f2b9d3, or refused as under 13) reaches ONLY these routes: see and finish
# the age check, and take their data or account away. Every other route answers 403 AGE_CHECK_DETAIL, whatever
# dependency the route itself declares (get_principal, require_human, ...). An owned agent passes only while its owner
# has passed (review safety #8: a reset or never-checked owner's agents stop too).
UNCHECKED_ROUTES = {("GET", "/v1/account/me"), ("POST", "/v1/account/confirm-age"),
                    ("POST", "/v1/account/confirm-adult"), ("POST", "/v1/account/export"),
                    ("DELETE", "/v1/account/me"), ("POST", "/v1/account/me/cancel-deletion"),
                    ("POST", "/v1/account/deactivate"), ("POST", "/v1/account/reactivate")}


def _route_in(request: Request | None, routes: set[tuple[str, str]]) -> bool:
    if request is None:
        return False
    path = request.url.path.rstrip("/")  # endswith: tolerate a proxy root path in front of /v1
    return any(request.method == m and path.endswith(p) for m, p in routes)


def _deactivated_may(request: Request | None) -> bool:
    return _route_in(request, DEACTIVATED_ROUTES)


def _unchecked_may(request: Request | None) -> bool:
    """Fail closed (review safety #7): without a request there is no route to match, so an unchecked human is refused.
    Callers outside a route (jobs) act for members who already passed; a dependency must pass its request on."""
    return request is not None and _route_in(request, UNCHECKED_ROUTES)


def _age_gate_passes(db: Session, user: User, request: Request | None) -> bool:
    """The sign-up age check (third-pass N5). An AI agent acts for its owner, so an owned agent passes only while the
    owner has passed (review safety #8); agents without an owner (group and system agents) are made by Agora itself."""
    if user.is_agent:
        if not user.owner_user_id:
            return True
        owner = db.get(User, user.owner_user_id)
        return owner is not None and owner.status != "deleted" and age_passed(owner)
    return age_passed(user) or _unchecked_may(request)


def _check_user_rate(request: Request | None, user_id: str) -> None:
    """Per-member rate limit (audit H6), counted once per request."""
    if request is None or getattr(request.state, "agora_user_rate_checked", False):
        return
    request.state.agora_user_rate_checked = True
    from .http import check_user_rate

    if not check_user_rate(request, user_id):
        raise HTTPException(status_code=429, detail="too many requests", headers={"Retry-After": "60"})


def _principal(authorization: str | None, db: Session, allow_banned: bool, request: Request | None = None) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized("missing bearer token")
    token = authorization.split(" ", 1)[1].strip()

    auth_time: datetime | None
    claims: dict = {}
    if token.startswith("dev:"):
        if not dev_auth_allowed(request):
            raise _unauthorized("dev tokens are disabled")
        parts = token.split(":")
        user = db.get(User, parts[1])
        if user is None:
            raise _unauthorized("unknown dev user")
        roles = set(parts[2].split(",")) if len(parts) > 2 and parts[2] else set()
        auth_time = _dev_auth_time(parts[3:])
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
        auth_time = _claims_auth_time(claims)
        if roles & STAFF_ROLES and not staff_step_up_ok(claims):  # audit N10: staff powers need two-step sign-in
            roles -= STAFF_ROLES
            log.info("staff roles withheld: token without a recent two-step sign-in")

    if user.status == "deleted" or (user.status == "banned" and not allow_banned):
        raise HTTPException(status_code=403, detail=f"account {user.status}")
    if user.status == "deactivated" and not _deactivated_may(request):
        raise HTTPException(status_code=403, detail="account deactivated")
    if user.status == "banned":
        roles.discard("admin")
        roles.discard("moderator")
        roles.add("banned")
    if user.is_admin and user.status != "banned" and (token.startswith("dev:") or staff_step_up_ok(claims)):
        roles.add("admin")
    if not _age_gate_passes(db, user, request):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    _check_user_rate(request, user.id)
    return Principal(user_id=user.id, roles=roles, is_agent=user.is_agent, auth_time=auth_time)


def _dev_auth_time(extra: list[str]) -> datetime | None:
    """Dev tokens are "fresh" unless they carry `at=<unix time>` (tests act as a stale session that way):
    dev:<user>:<roles>:at=<epoch>."""
    for part in extra:
        if part.startswith("at="):
            try:
                return datetime.fromtimestamp(int(part[3:]), UTC)
            except ValueError:
                return None
    return datetime.now(UTC)


def _claims_auth_time(claims: dict) -> datetime | None:
    """Keycloak puts `auth_time` (when the person last typed their credentials) in access tokens through the
    built-in `basic` scope; `iat` is only a fallback (a refreshed token gets a new `iat` without a sign-in)."""
    ts = claims.get("auth_time") or claims.get("iat")
    try:
        return datetime.fromtimestamp(int(ts), UTC) if ts else None
    except (TypeError, ValueError, OverflowError):
        return None


# ---- staff two-step sign-in (third-pass audit N10) ---------------------------------------------------------------
# Staff roles (admin, moderator) from a real token count only when the token shows a second factor: an `amr` value
# for one (OTP, security key, passkey) or an `acr` the realm gives for it, and a sign-in no older than the staff limit.
# This holds whatever client and identity provider issued the token, so a Google, Apple or ORCID login, or a plain
# password session in the member web app, gives member powers only; staff step up (sign in again with the second
# factor) to use staff routes. Dev tokens are unchanged. Env overrides: AGORA_STAFF_MFA_AMR, AGORA_STAFF_MFA_ACR
# (comma lists), AGORA_STAFF_MAX_AUTH_AGE (seconds).
STAFF_ROLES = frozenset({"admin", "moderator"})
_MFA_AMR_DEFAULT = "otp,totp,hwk,swk,mfa,webauthn,passkey"
_MFA_ACR_DEFAULT = "mfa,2,3,urn:agora:loa:mfa"


def _env_set(name: str, default: str) -> set[str]:
    import os

    return {x.strip() for x in os.environ.get(name, default).split(",") if x.strip()}


def staff_step_up_ok(claims: dict) -> bool:
    import os

    amr = claims.get("amr") or []
    amr = {amr} if isinstance(amr, str) else {str(x) for x in amr}
    mfa = bool(amr & _env_set("AGORA_STAFF_MFA_AMR", _MFA_AMR_DEFAULT)) or \
        str(claims.get("acr") or "") in _env_set("AGORA_STAFF_MFA_ACR", _MFA_ACR_DEFAULT)
    if not mfa:
        return False
    try:
        max_age = int(os.environ.get("AGORA_STAFF_MAX_AUTH_AGE", "43200"))
    except ValueError:
        max_age = 43200
    auth_time = claims.get("auth_time")
    if not isinstance(auth_time, int | float):
        return False
    return time.time() - float(auth_time) <= max_age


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


def age_passed(user: User) -> bool:
    """Passed the sign-up age check. `adult_confirmed` only ever comes from the birth-date check (agegate.py; the old
    bare "I am an adult" flags were cleared by migration c4e8a1f2b9d3, third-pass audit N5), so it implies the check."""
    return bool(user.age_checked or user.adult_confirmed)


AGE_CHECK_DETAIL = "finish the age check first (POST /v1/account/confirm-age)"
ADULT_ONLY_DETAIL = "this feature is for members 18 or older"


def require_member_human(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Principal:
    """Human who passed the sign-up age check (13 or older). Use on member actions that contact other people or
    join something (connect requests, groups, posts, DMs, help requests)."""
    user = db.get(User, p.user_id)
    if user is None or not age_passed(user):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    return p


def require_adult_human(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> Principal:
    """Human who is 18 or older. Only for paid, payment, escrow, contract and payout actions (minors cannot easily
    enter binding agreements; decided by the founder 2026-12-06). Everything else uses require_member_human."""
    user = db.get(User, p.user_id)
    if user is None or not age_passed(user):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    if not user.adult_confirmed:
        raise HTTPException(status_code=403, detail=ADULT_ONLY_DETAIL)
    return p


# ---- recent sign-in (third-pass audit N16) -----------------------------------------------------------------------
RECENT_AUTH = timedelta(minutes=5)
CLOCK_SKEW = timedelta(seconds=30)


def reauth_detail(action: str, window: timedelta = RECENT_AUTH) -> dict:
    return {"code": "reauth_required", "max_age": int(window.total_seconds()),
            "message": f"For your safety, sign in again (within the last {int(window.total_seconds() // 60)} minutes) "
                       f"to {action}."}


def is_recent_auth(p: Principal, window: timedelta = RECENT_AUTH) -> bool:
    return p.auth_time is not None and datetime.now(UTC) - p.auth_time <= window + CLOCK_SKEW


def require_recent_auth(p: Principal, action: str, window: timedelta = RECENT_AUTH) -> None:
    """Raise 401 {"code": "reauth_required", ...} unless the caller typed their credentials within `window`
    (same answer as the vault key replacement, so clients handle both alike: sign in again with max_age=0)."""
    if not is_recent_auth(p, window):
        raise HTTPException(status_code=401, detail=reauth_detail(action, window))
