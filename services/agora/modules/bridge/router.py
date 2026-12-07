"""Inbound webhooks: Zulip outgoing webhook and Mastodon admin webhook become core events."""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.db import get_db
from agora.core.models import User

from . import inbound

router = APIRouter(prefix="/bridge", tags=["bridge"])
DB = Depends(get_db)


def _user_id_by(db: Session, column: Any, value: str) -> str | None:
    return db.execute(select(User.id).where(column == value)).scalar_one_or_none()


@router.post("/zulip/events")
async def zulip_events(request: Request, db: Session = DB) -> dict[str, Any]:
    """The chat engine's outgoing webhook. `token` must be one of AGORA_ZULIP_WEBHOOK_TOKEN (the engine's bot token)."""
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "invalid json") from exc
    if not isinstance(payload, dict) or not inbound.token_ok(str(payload.get("token", ""))):
        raise HTTPException(401, "bad token")
    msg = payload.get("message") or {}
    if not isinstance(msg, dict) or not msg or msg.get("sender_email") == payload.get("bot_email"):
        return {"ok": True, "published": False, "response_not_required": True}  # malformed, or our own bot (no loops)
    ev = inbound.ingest_chat_message(db, msg, "webhook")
    # response_not_required: the engine must not post a reply (agents and bots answer through the bridge).
    return {"ok": True, "published": ev is not None, "response_not_required": True}


def verify_mastodon_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.strip())


@router.post("/mastodon/events")
async def mastodon_events(request: Request, db: Session = DB) -> dict[str, Any]:
    body = await request.body()
    if not verify_mastodon_signature(inbound.mastodon_webhook_secret(), body, request.headers.get("x-hub-signature")):
        raise HTTPException(401, "bad signature")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "invalid json") from exc
    event = payload.get("event", "")
    obj = payload.get("object") or {}
    if event not in ("status.created", "status.updated") or not obj.get("id"):
        return {"ok": True, "published": False}
    from .mastodon_client import normalize_status

    st = normalize_status(obj)
    events.publish(db, "feed.status", {
        "event": event, "status_id": st["id"], "account_id": st["account_id"],
        "user_id": _user_id_by(db, User.mastodon_account_id, st["account_id"]), "text": st["text"], "url": st["url"],
        "visibility": obj.get("visibility", "public"), "in_reply_to_id": obj.get("in_reply_to_id"), "created_at": st["created_at"]})
    return {"ok": True, "published": True}
