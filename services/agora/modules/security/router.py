"""Routes under /v1/security. Every route is for the human member themself (AI agents are refused)."""
from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from agora.core.db import get_db
from agora.modules.account.api import MemberHuman

from . import keycloak, service

router = APIRouter(prefix="/security", tags=["security"])
DB = Depends(get_db)
T = TypeVar("T")
UNAVAILABLE = "Sign-in settings are unavailable right now. Please try again in a few minutes."


def _current_sid(authorization: str | None) -> str | None:
    """The `sid` claim of the caller's (already verified) access token, to mark "this device". None for dev tokens."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, TypeError):
        return None
    sid = claims.get("sid") if isinstance(claims, dict) else None
    return str(sid) if sid else None


def _kc(fn: Callable[[], T]) -> T:
    try:
        return fn()
    except keycloak.KeycloakUnavailable as exc:
        raise HTTPException(503, UNAVAILABLE) from exc


@router.get("/overview")
def get_overview(p: MemberHuman, db: Session = DB, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    return _kc(lambda: service.overview(db, p.user_id, _current_sid(authorization)))


@router.get("/sessions")
def get_sessions(p: MemberHuman, db: Session = DB,
                 authorization: str | None = Header(default=None)) -> dict[str, Any]:
    return {"items": _kc(lambda: service.list_sessions(db, p.user_id, _current_sid(authorization)))}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, p: MemberHuman, db: Session = DB) -> dict[str, Any]:
    _kc(lambda: service.end_session(db, p.user_id, session_id))
    return {"ended": True}


@router.post("/sign-out-everywhere")
def sign_out_everywhere(p: MemberHuman, db: Session = DB) -> dict[str, Any]:
    """Ends every sign-in session and revokes AI connections, agent tokens and push registrations (audit N6).
    Works while Keycloak is down too: its logout is queued and retried ("sign_in": "queued", "ended": null)."""
    return service.sign_out_everywhere(db, p.user_id)


@router.get("/setup/{method}")
def get_setup(method: Literal["totp", "passkey", "recovery-codes", "password"], p: MemberHuman) -> dict[str, Any]:
    return service.setup_url(method)


@router.get("/known-devices")
def get_known_devices(p: MemberHuman, db: Session = DB) -> dict[str, Any]:
    """Coarse labels of where the member has signed in from (last 180 days), used for sign-in alerts."""
    return {"items": service.known_devices(db, p.user_id)}
