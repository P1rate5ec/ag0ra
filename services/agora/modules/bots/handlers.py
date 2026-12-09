from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe


@subscribe("chat.message")
def on_chat_message(db: Session, payload: dict[str, Any]) -> None:
    from . import dm, service

    if payload.get("is_dm"):
        dm.dispatch_dm(db, payload)  # member-bot DMs opened by POST /v1/bots/{bot_id}/dm
        return
    service.dispatch(db, payload)
