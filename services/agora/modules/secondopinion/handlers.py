from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api
from .models import Escalation, Expert


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        api.delete_user_data(db, uid)


def _by_deal(db: Session, deal_id: str | None) -> Escalation | None:
    if not deal_id:
        return None
    return db.execute(select(Escalation).where(Escalation.deal_id == deal_id)).scalars().first()


@subscribe("escrow.disputed")
def on_disputed(db: Session, payload: dict[str, Any]) -> None:
    esc = _by_deal(db, payload.get("deal_id"))
    if esc is None or esc.payment_state == "disputed":
        return
    esc.payment_state = "disputed"
    ex = db.execute(select(Expert).where(Expert.user_id == esc.claimed_by)).scalar_one_or_none()
    if ex is not None:
        ex.disputes_count += 1


@subscribe("escrow.released")
def on_released(db: Session, payload: dict[str, Any]) -> None:
    esc = _by_deal(db, payload.get("deal_id"))
    if esc is not None:
        esc.payment_state = "released"
