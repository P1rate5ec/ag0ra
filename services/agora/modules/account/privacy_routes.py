"""Routes for privacy toggles, deactivation and deletion grace. router.py adds them to its own router with `register`
(no nested router: FastAPI resolves nested routers per request, which is slow)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import lifecycle

DB = Depends(get_db)
PRINCIPAL = Depends(get_principal)
HUMAN = Depends(require_human)


class PrivacyIn(BaseModel):
    discoverable_by_email: bool | None = None
    search_engine_indexing: bool | None = None
    show_online_status: bool | None = None
    read_receipts: bool | None = None


def get_privacy(p: Principal = PRINCIPAL, db: Session = DB) -> dict[str, Any]:
    return lifecycle.privacy_prefs(db, p.user_id)


def put_privacy(body: PrivacyIn, p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    """Only the member (never their AI agent) changes these. `chat_applied` says if chat took the activity settings."""
    return lifecycle.update_privacy(db, p.user_id, body.model_dump())


def deactivate(p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    return {"status": "deactivated", **lifecycle.deactivate(db, p.user_id)}


def reactivate(p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    """Reachable while deactivated (core auth admits only this, GET /me and cancel-deletion)."""
    return lifecycle.reactivate(db, p.user_id)


def cancel_deletion(p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    return lifecycle.cancel_deletion(db, p.user_id)


ROUTES = [("GET", "/privacy", get_privacy), ("PUT", "/privacy", put_privacy), ("POST", "/deactivate", deactivate),
          ("POST", "/reactivate", reactivate), ("POST", "/me/cancel-deletion", cancel_deletion)]


def register(router: APIRouter) -> None:
    for method, path, fn in ROUTES:
        router.add_api_route(path, fn, methods=[method])
