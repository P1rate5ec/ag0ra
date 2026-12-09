"""Inbound webhooks: Zulip outgoing webhook and Mastodon admin webhook become core events."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.auth import Principal, require_admin
from agora.core.db import get_db
from agora.core.ids import utcnow
from agora.core.models import User

from . import inbound
from .models import WebhookDelivery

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


MASTODON_MAX_AGE = timedelta(hours=1)  # the engine retries a failed delivery for minutes, not hours
MASTODON_MAX_SKEW = timedelta(minutes=5)  # clock difference tolerated for timestamps in the future


def _fresh(created_at: object, now: datetime) -> bool:
    """The signed body's own `created_at` (Mastodon puts it on every webhook) must be recent."""
    if not isinstance(created_at, str):
        return False
    try:
        at = datetime.fromisoformat(created_at)  # 3.11+: accepts the trailing Z
    except ValueError:
        return False
    if at.tzinfo is None:
        return False
    return now - MASTODON_MAX_AGE <= at <= now + MASTODON_MAX_SKEW


def _first_delivery(db: Session, source: str, body: bytes, now: datetime) -> bool:
    """Record the delivery; False if this exact signed body was already accepted (replay or engine retry). The
    unique key makes concurrent duplicates collide; the row commits with the event it published, so a delivery
    whose processing failed (rolled back) is accepted again on retry."""
    db.execute(delete(WebhookDelivery).where(WebhookDelivery.created_at < now - 2 * MASTODON_MAX_AGE))
    try:
        with db.begin_nested():
            db.add(WebhookDelivery(key=f"{source}:{hashlib.sha256(body).hexdigest()}"))
            db.flush()
    except IntegrityError:
        return False
    return True


@router.post("/mastodon/events")
async def mastodon_events(request: Request, db: Session = DB) -> dict[str, Any]:
    """The feed engine's webhook: HMAC over the raw body (X-Hub-Signature), a fresh signed `created_at`, and each
    body accepted once (audit M4)."""
    body = await request.body()
    if not verify_mastodon_signature(inbound.mastodon_webhook_secret(), body, request.headers.get("x-hub-signature")):
        raise HTTPException(401, "bad signature")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "invalid json") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "invalid payload")
    event = payload.get("event", "")
    obj = payload.get("object") or {}
    if event not in ("status.created", "status.updated") or not isinstance(obj, dict) or not obj.get("id"):
        return {"ok": True, "published": False}
    now = utcnow()
    if not _fresh(payload.get("created_at"), now):
        raise HTTPException(400, "stale or missing created_at")
    if not _first_delivery(db, "mastodon", body, now):
        return {"ok": True, "published": False, "duplicate": True}
    from .mastodon_client import normalize_status

    st = normalize_status(obj)
    events.publish(db, "feed.status", {
        "event": event, "status_id": st["id"], "account_id": st["account_id"],
        "user_id": _user_id_by(db, User.mastodon_account_id, st["account_id"]), "text": st["text"], "url": st["url"],
        "visibility": obj.get("visibility", "public"), "in_reply_to_id": obj.get("in_reply_to_id"), "created_at": st["created_at"]})
    return {"ok": True, "published": True}


@router.get("/chat-safety")
def chat_safety_status(db: Session = DB, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Staff: live check of the chat engine's realm safety settings (DM permission, join policy, channel creation)
    plus the last state the worker recorded. `ok` false means unhealthy."""
    from . import realm_policy

    res = realm_policy.check()
    last = inbound.cursor(db, realm_policy.STATE_CURSOR).value or None
    return {**res.as_dict(), "last_worker_state": last}


@router.post("/chat-safety/apply")
def chat_safety_apply(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Staff: apply the realm safety settings now (idempotent) and return the new state."""
    from . import realm_policy

    return realm_policy.ensure().as_dict()
