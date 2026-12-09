"""Routes for the Chats screen (mounted under /v1). Members only (13+ check passed), never an AI agent alone."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service, status

router = APIRouter(prefix="/chat", tags=["chat"])
MEMBER = Depends(require_member_human)
DB = Depends(get_db)
_ID = r"^[A-Za-z0-9_:,.-]+$"


def _private(response: Response) -> None:
    # Previews are the member's private messages: never kept by a browser or proxy cache.
    response.headers["Cache-Control"] = "private, no-store"


class ReadIn(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=200, pattern=_ID)
    message_id: str = Field(min_length=1, max_length=64, pattern=_ID)


@router.get("/conversations")
def conversations(response: Response, p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    """Group channels and DMs with last-message preview, unread count, membership state and exact deep links."""
    _private(response)
    return service.list_conversations(db, p.user_id)


@router.get("/conversation")
def conversation(response: Response, id: str = Query(min_length=1, max_length=200, pattern=_ID),
                 p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    """One conversation (deep-link landing, e.g. from a notification). 404 unless the member is in it."""
    _private(response)
    out = service.list_conversations(db, p.user_id, only=id)
    item = next((c for c in out["conversations"] if c["conversation_id"] == id), None)
    if item is None:
        raise NotFound("conversation not found")
    return {**out, "conversation": item}


@router.get("/unread")
def unread(response: Response, p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    """Badge count for the navigation."""
    _private(response)
    out = service.list_conversations(db, p.user_id)
    return {"total": out["total_unread"], "conversations": sum(1 for c in out["conversations"] if c["unread"]),
            "engine": out["engine"]}


@router.post("/conversations/read")
def mark_read(body: ReadIn, p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    return service.mark_read(db, p.user_id, body.conversation_id, body.message_id)


@router.post("/read-all")
def read_all(p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    return service.mark_all_read(db, p.user_id)


@router.get("/status")
def provisioning(p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    """The member's chat account (ready / pending / failed / unavailable) and per-group channel membership."""
    from agora.core.models import User

    user = db.get(User, p.user_id)
    groups = service.groups_of(db, p.user_id)
    states = status.channel_states(db, user, [g.zulip_channel_id for g in groups if g.zulip_channel_id]) if user else {}
    label = {"ready": "member"}
    return {"account": status.account_status(db, p.user_id),
            "groups": [{"group_id": g.id, "title": g.name,
                        "membership": label.get(s, s) if (s := states.get(g.zulip_channel_id or "")) else "unavailable"}
                       for g in groups]}


@router.post("/status/retry")
def retry(p: Principal = MEMBER, db: Session = DB) -> dict[str, Any]:
    """Retry a failed or stuck chat set-up. Runs after commit / on the worker's next pass, never in this request."""
    channels = {g.zulip_channel_id for g in service.groups_of(db, p.user_id) if g.zulip_channel_id}
    return status.retry(db, p.user_id, channels)
