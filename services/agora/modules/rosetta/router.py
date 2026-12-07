from __future__ import annotations

from datetime import UTC
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.core.ids import utcnow

from . import service

router = APIRouter(prefix="/rosetta", tags=["rosetta"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class FeedbackIn(BaseModel):
    item_key: str
    verdict: Literal["useful", "not_new", "wrong"]


OPT_IN_NOTICE = ("The Blind Spot Report reads your profile and research with AI. Turn on AI features in Settings to "
                 "generate it; nothing is sent to the AI model until you do.")


def _needs_opt_in() -> dict:
    return {"report_id": None, "items": [], "stale": False, "generated_at": None, "needs_ai_opt_in": True,
            "notice": OPT_IN_NOTICE}


@router.get("/report")
def get_report(p: Human, db: DB) -> dict:
    """Own report. Generated (an LLM reads the member's profile) only for members who opted in to AI features
    (privacy default: no content used for AI unless opted in); otherwise an empty report says how to opt in.
    A stale report is refreshed only when the last run is old enough; otherwise it is returned marked stale."""
    row = service.get_row(db, p.user_id)
    if not service.ai_opted_in(db, p.user_id):
        return _needs_opt_in()
    if row is None or row.stale and (utcnow() - (row.generated_at if row.generated_at.tzinfo else row.generated_at.replace(tzinfo=UTC))
                                     ).total_seconds() > service.AUTO_REFRESH_MIN_HOURS * 3600:
        row = service.generate(db, p.user_id)
    return service.report_dict(row)


@router.post("/report/regenerate")
def regenerate(p: Human, db: DB) -> dict:
    if not service.ai_opted_in(db, p.user_id):
        raise Forbidden(OPT_IN_NOTICE)
    return service.report_dict(service.generate(db, p.user_id))


@router.post("/feedback")
def feedback(body: FeedbackIn, p: Me, db: DB) -> dict:
    row = service.get_row(db, p.user_id)
    if row is None:
        raise NotFound("no report")
    try:
        service.add_feedback(db, p.user_id, row, body.item_key, body.verdict)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    return {"ok": True}
