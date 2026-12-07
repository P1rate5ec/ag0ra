from __future__ import annotations

from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from agora.core.events import subscribe

from .models import Allowance, StandingTerms


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        db.execute(delete(Allowance).where(Allowance.owner_id == uid))
        db.execute(delete(StandingTerms).where(StandingTerms.subject_kind == "user", StandingTerms.subject_id == uid))
