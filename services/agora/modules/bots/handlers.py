from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe


@subscribe("chat.message")
def on_chat_message(db: Session, payload: dict[str, Any]) -> None:
    from . import service

    service.dispatch(db, payload)
