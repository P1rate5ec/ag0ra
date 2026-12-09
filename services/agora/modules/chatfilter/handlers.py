"""chat.message -> teen protection; the side-effect handler that hides a message in the chat engine."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.events import subscribe

from . import service


@subscribe("chat.message")
def on_chat_message(db: Session, payload: dict[str, Any]) -> None:
    service.screen(db, payload)


@sideeffects.handler(service.HIDE_KIND)
def hide_message(_db: Session, payload: dict[str, Any]) -> None:
    """Idempotent: the engine answers 400 for an already deleted message, which the bridge treats as done."""
    from agora.core.bridge import get_chat_bridge

    get_chat_bridge().delete_message(str(payload["message_id"]))
