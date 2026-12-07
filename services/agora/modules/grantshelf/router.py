from __future__ import annotations

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.core.ids import utcnow
from agora.modules.account.api import MemberHuman

from . import service
from .models import GrantAccess, GrantApplication, GrantDoc, GrantLoan


def _flag() -> None:
    """Ships OFF until funder-confidentiality legal review (docs/NEEDS_HUMAN.md)."""
    if os.environ.get("AGORA_FLAG_GRANTSHELF", "0") != "1":
        raise NotFound("feature not enabled")


router = APIRouter(prefix="/grantshelf", tags=["grantshelf"], dependencies=[Depends(_flag)])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class AppIn(BaseModel):
    funder: str = Field(min_length=1, max_length=200)
    scheme: str = Field(min_length=1, max_length=200)
    year: int = Field(ge=1990, le=2100)
    field: str = Field(min_length=1, max_length=200)
    outcome: Literal["funded", "not_funded"]
    score_band: str | None = Field(default=None, max_length=100)
    audience: dict | None = None


class DocIn(BaseModel):
    ciphertext: str
    nonce: str = Field(max_length=32)
    owner_wrapped_key: dict
    sha256: str = Field(min_length=64, max_length=64)
    redaction_confirmed: bool = False


class RequestIn(BaseModel):
    part: str
    message: str = Field(default="", max_length=1000)


class ApproveIn(BaseModel):
    wrapped_key: dict
    expires_in_hours: int = Field(default=72, ge=1, le=24 * 30)


class ThanksIn(BaseModel):
    text: str = Field(default="Thank you for lending your application.", max_length=500)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def _own_app(db: Session, app_id: str, p: Principal) -> GrantApplication:
    a = db.get(GrantApplication, app_id)
    if a is None or a.lender_id != p.user_id or a.status != "active":
        raise NotFound("application not found")
    return a


def _loan_for(db: Session, loan_id: str, p: Principal, role: str) -> GrantLoan:
    loan = db.get(GrantLoan, loan_id)
    who = loan.lender_id if loan and role == "lender" else (loan.borrower_id if loan else None)
    if loan is None or who != p.user_id:
        raise NotFound("loan not found")
    return loan


@router.get("/redaction-checklist")
def checklist(_: Me) -> dict:
    return {"checklist": service.REDACTION_CHECKLIST, "terms": service.TERMS, "notice": service.NOTICE}


@router.post("/applications", status_code=201)
def add_application(body: AppIn, p: Human, db: DB) -> dict:
    try:
        a = service.create_application(db, p.user_id, body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return service.app_meta(db, a, own=True)


@router.get("/applications/mine")
def my_applications(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(GrantApplication).where(GrantApplication.lender_id == p.user_id,
                                                      GrantApplication.status == "active")).scalars()
    return [service.app_meta(db, a, own=True) for a in rows]


@router.put("/applications/{app_id}/docs/{part}")
def upload_doc(app_id: str, part: str, body: DocIn, p: Human, db: DB) -> dict:
    a = _own_app(db, app_id, p)
    try:
        doc = service.put_doc(db, a, part, body.model_dump())
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"application_id": a.id, "part": part, "sha256": doc.sha256, "seal_id": doc.seal_id}


@router.get("/applications/{app_id}/docs/{part}")
def own_doc(app_id: str, part: str, p: Me, db: DB) -> dict:
    a = _own_app(db, app_id, p)
    doc = db.execute(select(GrantDoc).where(GrantDoc.application_id == a.id, GrantDoc.part == part)).scalar_one_or_none()
    if doc is None:
        raise NotFound("document not found")
    return {"part": part, "ciphertext": doc.ciphertext, "nonce": doc.nonce, "owner_wrapped_key": doc.owner_wrapped_key, "sha256": doc.sha256}


@router.delete("/applications/{app_id}")
def withdraw(app_id: str, p: Human, db: DB) -> dict:
    service.withdraw(db, _own_app(db, app_id, p))
    return {"ok": True}


@router.get("/search")
def search(p: Me, db: DB, funder: str = "", scheme: str = "", field: str = "", year: int | None = None) -> list[dict]:
    return service.search(db, p.user_id, funder, scheme, field, year)  # metadata only, never content


@router.post("/applications/{app_id}/loans", status_code=201)
def request_loan(app_id: str, body: RequestIn, p: MemberHuman, db: DB) -> dict:
    a = db.get(GrantApplication, app_id)
    if a is None:
        raise NotFound("application not found")
    try:
        loan = service.request_loan(db, a, p.user_id, body.part, body.message)
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    return service.loan_dict(db, loan, p.user_id)


@router.get("/loans/incoming")
def incoming(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(GrantLoan).where(GrantLoan.lender_id == p.user_id)).scalars()
    return [service.loan_dict(db, x, p.user_id) for x in rows]


@router.get("/loans/mine")
def mine(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(GrantLoan).where(GrantLoan.borrower_id == p.user_id)).scalars()
    return [service.loan_dict(db, x, p.user_id) for x in rows]


@router.get("/loans/{loan_id}/borrower-key")
def borrower_key(loan_id: str, p: Me, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "lender")
    from agora.modules.vault import api as vault_api

    key = vault_api.public_key(db, loan.borrower_id)
    if key is None:
        raise HTTPException(status_code=409, detail="borrower has not registered a vault key")
    return {"public_key": key}


@router.post("/loans/{loan_id}/approve")
def approve(loan_id: str, body: ApproveIn, p: Human, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "lender")
    try:
        service.approve(db, loan, body.wrapped_key, body.expires_in_hours)
    except ValueError as exc:
        raise _bad(exc) from exc
    return service.loan_dict(db, loan, p.user_id)


@router.post("/loans/{loan_id}/decline")
def decline(loan_id: str, p: Human, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "lender")
    if loan.status != "requested":
        raise HTTPException(status_code=409, detail="request is not pending")
    loan.status = "declined"
    return service.loan_dict(db, loan, p.user_id)


@router.post("/loans/{loan_id}/revoke")
def revoke(loan_id: str, p: Human, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "lender")
    loan.status, loan.revoked_at = "revoked", utcnow()
    return service.loan_dict(db, loan, p.user_id)


@router.post("/loans/{loan_id}/accept-terms")
def accept_terms(loan_id: str, p: MemberHuman, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "borrower")
    if loan.status != "approved":
        raise HTTPException(status_code=409, detail="loan is not approved")
    loan.terms_accepted_at = loan.terms_accepted_at or utcnow()
    return service.loan_dict(db, loan, p.user_id)


@router.get("/loans/{loan_id}/content")
def content(loan_id: str, p: Me, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "borrower")
    try:
        return service.open_loan(db, loan, p.user_id)
    except PermissionError as exc:
        db.commit()  # keep the denied-access log row
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except ValueError as exc:
        db.commit()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise NotFound(str(exc)) from exc


@router.get("/loans/{loan_id}/access-log")
def access_log(loan_id: str, p: Me, db: DB) -> list[dict]:
    loan = _loan_for(db, loan_id, p, "lender")
    rows = db.execute(select(GrantAccess).where(GrantAccess.loan_id == loan.id).order_by(GrantAccess.at)).scalars()
    return [{"action": r.action, "at": r.at.isoformat(), "watermark_id": loan.watermark_id} for r in rows]


@router.post("/loans/{loan_id}/thanks")
def thanks(loan_id: str, body: ThanksIn, p: Human, db: DB) -> dict:
    loan = _loan_for(db, loan_id, p, "borrower")
    if loan.status != "approved" or not loan.terms_accepted_at:
        raise Forbidden("open the loan first")
    try:
        from agora.modules.assists import api as assists_api
    except ImportError:
        return {"sent": False, "reason": "thank-you is not available yet"}
    a = assists_api.give(db, p.user_id, loan.lender_id, body.text, "grantshelf", loan.id)
    loan.thanked = True
    return {"sent": True, "assist": a}
