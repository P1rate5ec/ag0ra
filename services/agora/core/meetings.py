"""Video meetings on Agora's Jitsi: unguessable rooms and per-viewer signed join links.

Jitsi runs with JWT auth only (infra/docker-compose.yml: `AUTH_TYPE=jwt`, `JWT_APP_ID`, `JWT_APP_SECRET`,
`JWT_ACCEPTED_ISSUERS=$AGORA_JITSI_APP_ID`, `JWT_ACCEPTED_AUDIENCES=jitsi`, `XMPP_DOMAIN=meet.jitsi`), so a bare room
URL does not open. Rules:
- Never store a token or a signed URL anywhere that outlives a few minutes (chat messages, DB rows). Store or post
  the Agora link (`agora_link(kind, ref)`): a web page that calls `GET /v1/meet/{kind}/{ref}` with the member's
  session; that route checks membership through the resolver its module registered and returns a fresh,
  short-lived signed join URL for that viewer only (`issue`).
- A room name is derived from (kind, ref) with an HMAC under a server secret (`room_for_ref`): stable, so nothing
  needs storing, and unguessable without the secret. `new_room` gives a random one where a module stores names.
- Token claims: `aud=jitsi`, `iss=AGORA_JITSI_APP_ID` (default "agora", as compose), `sub=AGORA_JITSI_XMPP_DOMAIN`
  (default "meet.jitsi", compose `XMPP_DOMAIN`), `room` (lowercase, as Jitsi lowercases room names), `iat/nbf/exp`
  (short: AGORA_JITSI_TOKEN_MINUTES, default 20), `moderator`, and `context.user` with a per-room pseudonymous id and
  the member's pen name (or display name). Never an email, never the Agora user id.
Without AGORA_JITSI_APP_SECRET (dev, tests) links are unsigned and `signed` is False.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import jwt
from sqlalchemy.orm import Session

from .config import get_settings
from .errors import NotFound
from .ids import utcnow
from .models import User

DEFAULT_APP_ID = "agora"
DEFAULT_XMPP_DOMAIN = "meet.jitsi"
DEFAULT_TOKEN_MINUTES = 20
MAX_TOKEN_MINUTES = 120


@dataclass(frozen=True)
class MeetingAccess:
    """What a resolver grants a viewer: the room and whether they moderate it."""

    room: str
    moderator: bool = False
    features: dict[str, Any] = field(default_factory=dict)


Resolver = Callable[[Session, str, str], MeetingAccess | None]  # (db, ref, viewer_id) -> access or None
_resolvers: dict[str, Resolver] = {}


def register_resolver(kind: str, resolver: Resolver) -> None:
    """A module declares who may join meetings of `kind` (called at import time of the module)."""
    _resolvers[kind] = resolver


def kinds() -> list[str]:
    return sorted(_resolvers)


# ---- rooms --------------------------------------------------------------------------------------------------
def _room_key() -> bytes:
    s = get_settings()
    key = os.environ.get("AGORA_JITSI_APP_SECRET", "") or s.secrets_key or s.internal_webhook_secret
    return ("agora-meeting-room:" + key).encode()


def new_room(prefix: str = "agora") -> str:
    """A random room name (128 bits, lowercase)."""
    return f"{prefix}-{secrets.token_hex(16)}"


def room_for_ref(kind: str, ref: str, prefix: str = "agora") -> str:
    """The stable, unguessable room for (kind, ref)."""
    digest = hmac.new(_room_key(), f"{kind}:{ref}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{prefix}-{digest}"


# ---- links ----------------------------------------------------------------------------------------------------
def web_url() -> str:
    """The web app's base URL: AGORA_WEB_URL, else api.<domain> -> app.<domain>, else localhost:3000."""
    from urllib.parse import urlparse

    env = os.environ.get("AGORA_WEB_URL", "").rstrip("/")
    if env:
        return env
    u = urlparse(get_settings().public_base_url)
    if u.hostname and u.hostname.startswith("api."):
        return f"{u.scheme}://app.{u.hostname[4:]}" + (f":{u.port}" if u.port else "")
    return "http://localhost:3000"


def agora_link(kind: str, ref: str) -> str:
    """The link to post or store: carries no token; the web page fetches a signed link for whoever opens it."""
    return f"{web_url()}/meet/{kind}/{ref}"


def token_minutes() -> int:
    try:
        n = int(os.environ.get("AGORA_JITSI_TOKEN_MINUTES", "") or DEFAULT_TOKEN_MINUTES)
    except ValueError:
        n = DEFAULT_TOKEN_MINUTES
    return max(1, min(n, MAX_TOKEN_MINUTES))


def _pseudonym(room: str, user_id: str) -> str:
    """A per-room id for the viewer: lets Jitsi tell participants apart without learning Agora user ids."""
    return hmac.new(_room_key(), f"jitsi-user:{room}:{user_id}".encode(), hashlib.sha256).hexdigest()[:24]


def mint_token(room: str, user_id: str, display_name: str, moderator: bool, *, minutes: int | None = None,
               features: dict[str, Any] | None = None) -> str | None:
    """HS256 room token for one viewer, or None when AGORA_JITSI_APP_SECRET is unset (dev)."""
    secret = os.environ.get("AGORA_JITSI_APP_SECRET", "")
    if not secret:
        return None
    now = utcnow()
    mins = minutes if minutes is not None else token_minutes()
    claims = {
        "aud": "jitsi", "iss": os.environ.get("AGORA_JITSI_APP_ID", "") or DEFAULT_APP_ID,
        "sub": os.environ.get("AGORA_JITSI_XMPP_DOMAIN", "") or DEFAULT_XMPP_DOMAIN, "room": room.lower(),
        "iat": int(now.timestamp()), "nbf": int(now.timestamp()) - 10,
        "exp": int((now + timedelta(minutes=mins)).timestamp()), "moderator": bool(moderator),
        "context": {"user": {"id": _pseudonym(room, user_id), "name": (display_name or "A member")[:80],
                             "moderator": bool(moderator)},
                    "features": {"recording": False, "livestreaming": False, **(features or {})}},
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def join_url(room: str, user_id: str, display_name: str, moderator: bool, *, minutes: int | None = None,
             features: dict[str, Any] | None = None) -> dict[str, Any]:
    """{url, room, jwt, signed, expires_in_s} for one viewer. Hand it to that viewer only; never store it."""
    room = room.lower()
    mins = minutes if minutes is not None else token_minutes()
    token = mint_token(room, user_id, display_name, moderator, minutes=mins, features=features)
    url = f"{get_settings().jitsi_base_url.rstrip('/')}/{room}"
    if token:
        url = f"{url}?jwt={token}"
    return {"url": url, "room": room, "jwt": token, "signed": token is not None,
            "expires_in_s": mins * 60 if token else None}


def viewer_name(db: Session, user_id: str) -> str:
    """Pen name when the member uses one, else their display name."""
    try:
        from agora.modules.profile import api as profile

        persona = profile.persona_for(db, user_id)
        if persona and persona.get("pen_name"):
            return str(persona["pen_name"])
    except Exception:  # noqa: BLE001, S110 - profile module missing or broken: fall back to the display name
        pass
    u = db.get(User, user_id)
    return (u.display_name if u else "") or "A member"


def issue(db: Session, kind: str, ref: str, viewer_id: str) -> dict[str, Any]:
    """A fresh signed join link for `viewer_id`, after the module's resolver checked they may join.
    Unknown kind, unknown ref and "not allowed" all answer the same 404."""
    resolver = _resolvers.get(kind)
    access = resolver(db, ref, viewer_id) if resolver else None
    if access is None:
        raise NotFound("meeting not found")
    out = join_url(access.room, viewer_id, viewer_name(db, viewer_id), access.moderator, features=access.features)
    out["kind"], out["moderator"] = kind, access.moderator
    return out
