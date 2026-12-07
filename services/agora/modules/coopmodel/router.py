from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import calc
from . import service as svc
from .models import CMContribution, CMLicense, CMModelVersion, CMRound, CMStatement


def _flag() -> None:
    if os.environ.get("AGORA_FLAG_COOPMODEL", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/coopmodel", tags=["coopmodel"], dependencies=[Depends(_flag)])


class CoopIn(BaseModel):
    group_id: str
    name: str = Field(max_length=200)
    purpose: str = Field(default="", max_length=2000)
    base_model: str = Field(default="", max_length=200)
    rulebook: dict[str, Any] | None = None
    training_location: dict[str, Any] | None = None


class GroupIn(BaseModel):
    group_id: str


class ProposalIn(BaseModel):
    action: str
    payload: dict[str, Any] = Field(default_factory=dict)
    title: str = Field(max_length=300)


class ContribIn(BaseModel):
    group_id: str
    name: str = Field(max_length=200)
    descriptor: dict[str, Any] = Field(default_factory=dict)
    sha256: str = Field(max_length=64)
    weight: int = 1


class CompleteIn(BaseModel):
    model_sha256: str = Field(max_length=64)


class PreviewIn(BaseModel):
    amount_minor: int
    version_id: str


def _council(db: Session, coop_id: str, uid: str):
    coop = svc.get_coop(db, coop_id)
    svc.require_council(db, coop, uid)
    return coop


@router.post("/coops", status_code=201)
def create(body: CoopIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.coop_view(db, svc.create_coop(db, p.user_id, body.group_id, body.name, body.purpose, body.base_model,
                                             body.rulebook, body.training_location))


@router.get("/coops/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for g in groups.groups_of(db, p.user_id):
        for m in db.execute(select(svc.CMMember).where(svc.CMMember.group_id == g.id, svc.CMMember.status == "active")).scalars():
            out.append(svc.coop_view(db, svc.get_coop(db, m.coop_id)))
    return out


@router.get("/coops/{coop_id}")
def get_coop(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.coop_view(db, _council(db, coop_id, p.user_id))


@router.post("/coops/{coop_id}/applications", status_code=201)
def apply(coop_id: str, body: GroupIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    m = svc.apply(db, p.user_id, coop_id, body.group_id)
    return {"member_id": m.id, "status": m.status}


@router.get("/coops/{coop_id}/applications")
def applications(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    return [{"member_id": m.id, "group_id": m.group_id} for m in svc.members(db, coop_id, "pending")]


@router.post("/coops/{coop_id}/proposals", status_code=201)
def propose(coop_id: str, body: ProposalIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    """Opens a governance vote in the council group; vote with POST /v1/governance/... as usual."""
    return svc.propose(db, p.user_id, coop_id, body.action, body.payload, body.title)


@router.post("/coops/{coop_id}/contributions", status_code=201)
def contribute(coop_id: str, body: ContribIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c = svc.add_contribution(db, p.user_id, coop_id, body.group_id, body.name, body.descriptor, body.sha256, body.weight)
    return {"id": c.id, "sha256": c.sha256, "seal_id": c.seal_id, "status": c.status}


@router.get("/coops/{coop_id}/contributions")
def contributions(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    rows = db.execute(select(CMContribution).where(CMContribution.coop_id == coop_id)).scalars()
    return [{"id": c.id, "group_id": c.group_id, "name": c.name, "descriptor": c.descriptor, "sha256": c.sha256,
             "seal_id": c.seal_id, "weight": c.weight, "status": c.status} for c in rows]


@router.post("/contributions/{contribution_id}/withdraw")
def withdraw(contribution_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"id": contribution_id, "status": svc.withdraw_contribution(db, p.user_id, contribution_id).status}


@router.get("/coops/{coop_id}/rounds")
def rounds(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    return [{"id": r.id, "number": r.number, "status": r.status, "location": r.location, "job_ref": r.job_ref,
             "weights": r.weights} for r in db.execute(select(CMRound).where(CMRound.coop_id == coop_id)
                                                       .order_by(CMRound.number)).scalars()]


@router.post("/rounds/{round_id}/complete", status_code=201)
def complete(round_id: str, body: CompleteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    v = svc.complete_round(db, p.user_id, round_id, body.model_sha256)
    return _version(v)


def _version(v: CMModelVersion) -> dict:
    return {"id": v.id, "version": v.version, "sha256": v.sha256, "status": v.status, "shares_bps": v.shares,
            "shares_total_bps": sum(v.shares.values()), "register_history": v.register_history,
            "ip_record_id": v.ip_record_id, "licence": v.licence}


@router.get("/coops/{coop_id}/versions")
def versions(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    return [_version(v) for v in db.execute(select(CMModelVersion).where(CMModelVersion.coop_id == coop_id)
                                            .order_by(CMModelVersion.version)).scalars()]


@router.get("/coops/{coop_id}/licenses")
def licenses(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    return [{"id": x.id, "version_id": x.version_id, "licensee": x.licensee, "terms": x.terms}
            for x in db.execute(select(CMLicense).where(CMLicense.coop_id == coop_id)).scalars()]


@router.post("/coops/{coop_id}/revenue/preview")
def preview(coop_id: str, body: PreviewIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    coop = _council(db, coop_id, p.user_id)
    v = db.get(CMModelVersion, body.version_id)
    if v is None or v.coop_id != coop_id:
        raise NotFound()
    reserve, lines = calc.revenue_lines(body.amount_minor, coop.rulebook["revenue_split_bps"]["reserve"], v.shares)
    return {"reserve_minor": reserve, "lines": lines, "statement_only": True}


@router.get("/coops/{coop_id}/statements")
def statements(coop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    _council(db, coop_id, p.user_id)
    return [{"id": s.id, "version_id": s.version_id, "period": s.period, "amount_minor": s.amount_minor, "currency": s.currency,
             "reserve_minor": s.reserve_minor, "lines": s.lines, "statement_only": True,
             "note": "A computation only. Any payout goes through payments/escrow in sandbox."}
            for s in db.execute(select(CMStatement).where(CMStatement.coop_id == coop_id)).scalars()]


@router.post("/coops/{coop_id}/leave")
def leave(coop_id: str, body: GroupIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.leave(db, p.user_id, coop_id, body.group_id)
