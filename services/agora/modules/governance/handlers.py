from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import disputes


@subscribe("governance.vote_closed")
def _on_vote_closed(db: Session, payload: dict[str, Any]) -> None:
    disputes.on_vote_closed(db, payload)
