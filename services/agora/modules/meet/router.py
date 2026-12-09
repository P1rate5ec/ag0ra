"""`GET /v1/meet/{kind}/{ref}`: a fresh, short-lived signed Jitsi link for the signed-in member, if the module that
owns `kind` says they may join. The answer carries a token: it is marked no-store and is never logged or kept."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from agora.core import meetings
from agora.core.auth import Principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import chat_calls  # noqa: F401  (registers the `chat` kind: the chat engine's call button)

router = APIRouter(prefix="/meet", tags=["meet"])


@router.get("/{kind}/{ref}")
def join(kind: str, ref: str, response: Response, p: Principal = Depends(require_human),
         db: Session = Depends(get_db)) -> dict:
    if len(kind) > 32 or len(ref) > 64:
        raise NotFound("meeting not found")
    out = meetings.issue(db, kind, ref, p.user_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return {k: out[k] for k in ("url", "room", "signed", "expires_in_s", "moderator", "kind")}
