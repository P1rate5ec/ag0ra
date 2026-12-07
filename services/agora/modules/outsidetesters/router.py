from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service
from .models import Enrollment, Finding

router = APIRouter(prefix="/outsidetesters", tags=["outsidetesters"])
DB = Annotated[Session, Depends(get_db)]


def _flag() -> None:
    if not service.enabled():
        raise HTTPException(status_code=404, detail="feature not enabled")


Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]
On = Depends(_flag)


class ProgrammeIn(BaseModel):
    owner_group_id: str
    title: str = Field(min_length=1, max_length=200)
    model_label: str = Field(min_length=1, max_length=200)
    domain: str
    field: str = Field(min_length=1, max_length=80)
    scope: str = Field(min_length=1, max_length=8000)
    rules: str = Field(min_length=1, max_length=8000)
    finding_definition: str = Field(min_length=1, max_length=4000)
    bounty_table: dict[str, int] = Field(default_factory=dict)
    currency: str = "USD"
    arbiter_id: str
    disclosure_days: int = 90


class EnrollIn(BaseModel):
    agree_to_rules: bool


class VetIn(BaseModel):
    approve: bool


class FindingIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    severity: str


class TriageIn(BaseModel):
    decision: str
    severity: str | None = None


class DisputeIn(BaseModel):
    statement: str = Field(min_length=1, max_length=4000)


class ArbitrateIn(BaseModel):
    accept: bool
    severity: str | None = None


def _prog(p) -> dict:
    return {"id": p.id, "owner_group_id": p.owner_group_id, "title": p.title, "model_label": p.model_label,
            "domain": p.domain, "field": p.field, "scope": p.scope, "rules": p.rules,
            "finding_definition": p.finding_definition, "severity_scale": list(service.SEVERITIES),
            "bounty_table": p.bounty_table, "currency": p.currency, "arbiter_id": p.arbiter_id,
            "disclosure_days": p.disclosure_days, "status": p.status}


@router.post("/programmes", dependencies=[On])
def create(body: ProgrammeIn, db: DB, me: Human) -> dict:
    return _prog(service.create_programme(db, me.user_id, body.model_dump()))


@router.get("/programmes/{pid}", dependencies=[On])
def get(pid: str, db: DB, _: Me) -> dict:
    return _prog(service.get_programme(db, pid))  # programme terms are meant to be read by prospective testers


@router.post("/programmes/{pid}/enroll", dependencies=[On])
def enroll(pid: str, body: EnrollIn, db: DB, me: Human) -> dict:
    e = service.enroll(db, service.get_programme(db, pid), me.user_id, body.agree_to_rules)
    return {"id": e.id, "status": e.status, "evidence": e.evidence}


@router.get("/programmes/{pid}/enrollments", dependencies=[On])
def enrollments(pid: str, db: DB, me: Me) -> list[dict]:
    p = service.get_programme(db, pid)
    if not service.is_owner(db, p, me.user_id):
        raise NotFound("programme not found")
    rows = db.execute(select(Enrollment).where(Enrollment.programme_id == p.id)).scalars()
    return [{"id": e.id, "tester_id": e.tester_id, "status": e.status, "evidence": e.evidence} for e in rows]


@router.post("/programmes/{pid}/enrollments/{eid}/vet", dependencies=[On])
def vet(pid: str, eid: str, body: VetIn, db: DB, me: Human) -> dict:
    e = service.vet(db, service.get_programme(db, pid), me.user_id, eid, body.approve)
    return {"id": e.id, "status": e.status}


@router.post("/programmes/{pid}/sessions", dependencies=[On])
def open_room(pid: str, db: DB, me: Human) -> dict:
    s = service.open_room(db, service.get_programme(db, pid), me.user_id)
    return {"id": s.id, "room_ref": s.room_ref, "status": s.status}


@router.post("/programmes/{pid}/sessions/{sid}/close", dependencies=[On])
def close_room(pid: str, sid: str, db: DB, me: Me) -> dict:
    s = service.close_room(db, service.get_programme(db, pid), me.user_id, sid)
    return {"id": s.id, "status": s.status}


@router.post("/programmes/{pid}/findings", dependencies=[On])
def submit(pid: str, body: FindingIn, db: DB, me: Human) -> dict:
    return service.finding_dict(service.submit_finding(db, service.get_programme(db, pid), me.user_id, body.title,
                                                       body.body, body.severity))


@router.get("/programmes/{pid}/findings", dependencies=[On])
def findings(pid: str, db: DB, me: Me) -> list[dict]:
    p = service.get_programme(db, pid)
    rows = db.execute(select(Finding).where(Finding.programme_id == p.id).order_by(Finding.created_at)).scalars()
    return [service.finding_dict(f) for f in rows if service.can_see_finding(db, p, f, me.user_id)]


@router.post("/programmes/{pid}/findings/{fid}/triage", dependencies=[On])
def triage(pid: str, fid: str, body: TriageIn, db: DB, me: Human) -> dict:
    return service.finding_dict(service.triage(db, service.get_programme(db, pid), me.user_id, fid, body.decision,
                                               body.severity))


@router.post("/programmes/{pid}/findings/{fid}/dispute", dependencies=[On])
def dispute(pid: str, fid: str, body: DisputeIn, db: DB, me: Human) -> dict:
    return service.finding_dict(service.dispute(db, service.get_programme(db, pid), me.user_id, fid, body.statement))


@router.post("/programmes/{pid}/findings/{fid}/arbitrate", dependencies=[On])
def arbitrate(pid: str, fid: str, body: ArbitrateIn, db: DB, me: Human) -> dict:
    return service.finding_dict(service.arbitrate(db, service.get_programme(db, pid), me.user_id, fid, body.accept,
                                                  body.severity))


@router.get("/programmes/{pid}/badge", dependencies=[On])
def badge(pid: str, db: DB) -> dict:
    return service.badge(db, service.get_programme(db, pid))


@router.get("/programmes/{pid}/disclosures", dependencies=[On])
def disclosures(pid: str, db: DB) -> list[dict]:
    return service.disclosures(db, service.get_programme(db, pid))
