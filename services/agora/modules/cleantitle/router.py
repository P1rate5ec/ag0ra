from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound

from . import service
from .models import CleanReport


def _flag() -> None:
    if os.environ.get("AGORA_FLAG_CLEANTITLE", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/cleantitle", tags=["cleantitle"], dependencies=[Depends(_flag)])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class CheckIn(BaseModel):
    item_id: str
    purpose: str = "commercial"
    field: str | None = Field(default=None, max_length=300)
    on: str | None = None
    derivative: bool = True


class AttachIn(BaseModel):
    deal_id: str = Field(min_length=1, max_length=64)


def _can_view_title(db: Session, title_id: str, user_id: str) -> bool:
    from agora.modules.ipregistry import api as ip

    return ip.get_title(db, title_id, user_id) is not None


def _report(db: Session, report_id: str, p: Principal) -> CleanReport:
    row = db.get(CleanReport, report_id)
    if row is None or not (row.requested_by == p.user_id or _can_view_title(db, row.title_id, p.user_id)):
        raise NotFound("report not found")
    return row


@router.post("/check")
def check(body: CheckIn, p: Me, db: DB) -> dict:
    """Anyone who can see the title may check it (agents too: it only reads declarations)."""
    if not _can_view_title(db, body.item_id, p.user_id):
        raise NotFound("title not found")
    use = {"purpose": body.purpose, "field": body.field, "on": body.on, "derivative": body.derivative}
    try:
        row = service.check(db, body.item_id, use, p.user_id, viewer_id=p.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return service.to_dict(row)


@router.get("/reports/{report_id}")
def get_report(report_id: str, p: Me, db: DB) -> dict:
    return service.to_dict(_report(db, report_id, p))


@router.get("/items/{item_id}/reports")
def item_reports(item_id: str, p: Me, db: DB) -> dict:
    if not _can_view_title(db, item_id, p.user_id):
        raise NotFound("title not found")
    rows = db.execute(select(CleanReport).where(CleanReport.title_id == item_id)
                      .order_by(CleanReport.created_at.desc())).scalars()
    return {"reports": [service.to_dict(r) for r in rows], "statement": service.STATEMENT}


@router.post("/reports/{report_id}/attach")
def attach(report_id: str, body: AttachIn, p: Human, db: DB) -> dict:
    """Attach a sealed report to an escrow Deal Card. Only the requester may attach; the deal must be theirs."""
    row = _report(db, report_id, p)
    if row.requested_by != p.user_id:
        raise Forbidden("only the person who ran the check can attach it")
    try:
        from agora.modules.escrow import api as escrow_api

        deal = escrow_api.deal_status(db, body.deal_id)
    except ImportError:
        deal = None
    except Exception:  # noqa: BLE001 - unknown deal
        raise NotFound("deal not found") from None
    if deal is not None and p.user_id not in {deal.get("created_by"), deal.get("seller_id"), deal.get("buyer_id")}:
        raise NotFound("deal not found")
    return service.to_dict(service.attach_to_deal(db, row, body.deal_id))
