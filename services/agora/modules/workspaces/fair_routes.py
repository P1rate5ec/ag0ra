"""Routes for usage-based shares, sponsors and the pay-it-forward pool (included by router.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db
from agora.modules.staffaudit import api as staffaudit

from . import fairshare, service

router = APIRouter()


class UsageIn(BaseModel):
    usage: dict[str, int]
    period: int | None = None


class SponsorIn(BaseModel):
    beneficiary_user_id: str
    max_monthly_minor: int


class AmountIn(BaseModel):
    amount_minor: int


class GrantIn(BaseModel):
    workspace_id: str
    amount_minor: int
    reason: str = ""


def _off() -> JSONResponse:
    return JSONResponse({"detail": "feature not enabled"}, status_code=404)


@router.put("/{workspace_id}/usage")
def put_usage(workspace_id: str, body: UsageIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    return fairshare.record_usage(db, ws, p.user_id, body.usage, body.period)


@router.get("/{workspace_id}/usage")
def get_usage(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    period, usage = fairshare.latest_usage(db, ws)
    return {"period": period, "usage": usage, "shares_bp": fairshare.shares_bp(usage) if usage else {},
            "note": "Shares follow actual usage. They are a suggestion for who pays what; Agora does not hold funds."}


@router.post("/{workspace_id}/sponsors", status_code=201)
def add_sponsor(workspace_id: str, body: SponsorIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if not fairshare.sponsors_enabled():
        return _off()
    ws = service.get_workspace(db, workspace_id)
    s = fairshare.add_sponsorship(db, ws, p.user_id, body.beneficiary_user_id, body.max_monthly_minor)
    return {"id": s.id, "max_monthly_minor": s.max_monthly_minor}


@router.delete("/{workspace_id}/sponsors/{sponsorship_id}")
def revoke_sponsor(workspace_id: str, sponsorship_id: str, db: Session = Depends(get_db),
                   p: Principal = Depends(require_human)):
    if not fairshare.sponsors_enabled():
        return _off()
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    fairshare.revoke_sponsorship(db, ws, sponsorship_id, p.user_id)
    return {"revoked": True}


@router.post("/{workspace_id}/sponsors/settle")
def settle(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if not fairshare.sponsors_enabled():
        return _off()
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    return {"settled": fairshare.settle_sponsors(db, ws, p.user_id)}


@router.post("/pool/donate")
def donate(body: AmountIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if not fairshare.sponsors_enabled():
        return _off()
    return {"ok": fairshare.pool_donate(db, p.user_id, body.amount_minor),
            "note": "A ledger record in your wallet; Agora never holds the money (the payment processor does)."}


@router.post("/pool/grant")
def grant(body: GrantIn, db: Session = Depends(get_db), p: Principal = Depends(require_admin)):
    if not fairshare.sponsors_enabled():
        return _off()
    staffaudit.record(db, p, "workspaces.pool_grant", [], ("workspace", body.workspace_id), body.reason)
    return {"ok": fairshare.pool_grant(db, service.get_workspace(db, body.workspace_id), p.user_id,
                                       body.amount_minor, body.reason)}
