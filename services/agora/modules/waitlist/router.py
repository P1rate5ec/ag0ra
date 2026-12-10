"""Waitlist routes. Public (no sign-in): status, join, confirm, unsubscribe. Staff: human admins only, audited."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_admin
from agora.core.db import get_db
from agora.modules.tripwire.api import exports_open

from . import limits, service, staff
from .addresses import InvalidEmail, normalise_email

router = APIRouter(prefix="/waitlist", tags=["waitlist"])


class JoinIn(BaseModel):
    email: str = Field(max_length=320)
    field: str = Field(max_length=32)
    field_other: str | None = Field(default=None, max_length=60)
    consent: bool = False
    consent_version: str = Field(max_length=40)
    lang: str = Field(default="en", max_length=5)


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


class EraseIn(ReasonIn):
    email: str = Field(max_length=320)


def human_admin(p: Principal = Depends(require_admin)) -> Principal:
    if p.is_agent:
        raise HTTPException(status_code=403, detail="AI agents cannot do this; a human must approve")
    return p


def _audit(db: Session, p: Principal, action: str, reason: str) -> None:
    from agora.modules.staffaudit import api as staffaudit

    staffaudit.record(db, p, action, (), ("waitlist", action.split(".", 1)[1]), reason)


@router.get("/status")
def status() -> dict:
    return service.status()


@router.post("/join", status_code=202)
def join(body: JoinIn, request: Request, db: Session = Depends(get_db)) -> dict:
    if not service.is_open():
        raise HTTPException(status_code=403, detail=service.CLOSED_DETAIL)
    try:
        address = normalise_email(body.email)
    except InvalidEmail as exc:
        raise HTTPException(status_code=422, detail=f"Email: {exc}") from None
    ip = request.client.host if request.client else None
    if not limits.allow_join(request.app.state, ip, address):
        raise HTTPException(status_code=429, detail="Too many tries. Wait a minute and try again.")
    return service.join(db, address, body.field, body.field_other, body.consent, body.consent_version, body.lang)


@router.post("/confirm")
def confirm(body: TokenIn, db: Session = Depends(get_db)) -> dict:
    return service.confirm(db, body.token)


@router.post("/unsubscribe")
def unsubscribe(body: TokenIn, db: Session = Depends(get_db)) -> dict:
    """From the web page (the token travels in the page's #fragment, then in this body; never in a logged URL)."""
    return service.unsubscribe(db, body.token)


@router.post("/unsubscribe/one-click")
def unsubscribe_one_click(token: str = Query(min_length=1, max_length=200), db: Session = Depends(get_db)) -> dict:
    """RFC 8058 one-click (the List-Unsubscribe-Post header): mail clients POST here; the body is ignored."""
    return service.unsubscribe(db, token)


@router.get("/admin/summary")
def admin_summary(p: Principal = Depends(human_admin), db: Session = Depends(get_db)) -> dict:
    """Counts only, still audited like export and erase (who looked at the waitlist, and when)."""
    _audit(db, p, "waitlist.summary", "waitlist counts (no addresses)")
    return staff.summary(db)


@router.post("/admin/export", dependencies=[Depends(exports_open)])  # audit N15: the exports kill switch
def admin_export(body: ReasonIn, p: Principal = Depends(human_admin), db: Session = Depends(get_db)) -> dict:
    _audit(db, p, "waitlist.export", body.reason)
    return {"items": staff.export(db)}


@router.post("/admin/erase")
def admin_erase(body: EraseIn, p: Principal = Depends(human_admin), db: Session = Depends(get_db)) -> dict:
    _audit(db, p, "waitlist.erase", body.reason)
    return {"removed": staff.erase(db, body.email)}
