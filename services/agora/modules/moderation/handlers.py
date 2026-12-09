"""Event subscriptions (auto-flag chat/feed content, erase data of deleted users) and side-effect outbox handlers."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.events import subscribe

from . import service
from .filter import check_text


def _flag(db: Session, kind: str, target_id: str | None, payload: dict[str, Any]) -> None:
    if not target_id:
        return
    allowed, reasons = check_text(str(payload.get("text") or ""))
    if not allowed:
        service.auto_flag(db, kind, str(target_id), payload.get("user_id"), reasons)


@subscribe("chat.message")
def on_chat_message(db: Session, payload: dict[str, Any]) -> None:
    _flag(db, "chat_message", payload.get("message_id"), payload)


@subscribe("feed.status")
def on_feed_status(db: Session, payload: dict[str, Any]) -> None:
    _flag(db, "feed_status", payload.get("status_id"), payload)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        service.erase_user(db, payload["user_id"])


# ---- side-effect outbox handlers (engine calls after commit; state-based, so idempotent and retry-safe)
@sideeffects.handler(service.CHAT_BLOCK)
def _chat_block(db: Session, payload: dict[str, Any]) -> None:
    service.apply_chat_block(db, payload["blocker_id"], payload["blocked_id"])


@sideeffects.handler(service.FEED_BLOCK)
def _feed_block(db: Session, payload: dict[str, Any]) -> None:
    service.apply_feed_block(db, payload["blocker_id"], payload["blocked_id"])


@sideeffects.handler(service.CHAT_DEACTIVATE)
def _chat_deactivate(db: Session, payload: dict[str, Any]) -> None:
    service.apply_chat_deactivate(db, payload["user_id"])


@sideeffects.handler(service.FEED_SUSPEND)
def _feed_suspend(db: Session, payload: dict[str, Any]) -> None:
    service.apply_feed_suspend(db, payload["user_id"])
