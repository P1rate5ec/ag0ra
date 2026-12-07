from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.groups import groups_of

from . import service
from .models import Engagement, Lab, LabStaff

router = APIRouter(prefix="/ftlabs", tags=["ftlabs"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class LabIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    field: str = Field(min_length=1, max_length=80)
    capacity: int = 3
    description: str = ""


class StaffIn(BaseModel):
    user_id: str
    title: str = "expert"


class RequestIn(BaseModel):
    group_id: str
    goal: str = Field(min_length=1, max_length=4000)
    base_model: str = Field(min_length=1, max_length=200)
    training_location: str = "group_workspace"


class ScopeIn(BaseModel):
    milestones: list[dict] = Field(default_factory=list)
    acceptance_exam_id: str
    acceptance_threshold: float
    price_minor: int = 0
    currency: str = "USD"


class SourceIn(BaseModel):
    descriptor: dict
    licence: str
    consent_basis: str
    sha256: str | None = Field(default=None, min_length=64, max_length=64)


class CardIn(BaseModel):
    kind: str
    content: dict


class JobIn(BaseModel):
    spec: dict


class EvalIn(BaseModel):
    run_id: str


class HandoverIn(BaseModel):
    weights_sha256: str = Field(min_length=64, max_length=64)
    note: str = ""


def _lab(lab: Lab, db: Session) -> dict:
    staff = db.execute(select(LabStaff).where(LabStaff.lab_id == lab.id)).scalars()
    return {"id": lab.id, "name": lab.name, "field": lab.field, "capacity": lab.capacity,
            "description": lab.description, "staff": [{"user_id": s.user_id, "title": s.title} for s in staff]}


@router.get("/labs")
def labs(db: DB, _: Me) -> list[dict]:
    return [_lab(lab, db) for lab in db.execute(select(Lab)).scalars()]


@router.post("/labs")
def create_lab(body: LabIn, db: DB, me: Human) -> dict:
    return _lab(service.create_lab(db, me, body.name, body.field, body.capacity, body.description), db)


@router.post("/labs/{lab_id}/staff")
def add_staff(lab_id: str, body: StaffIn, db: DB, me: Human) -> dict:
    s = service.add_staff(db, me, lab_id, body.user_id, body.title)
    return {"lab_id": s.lab_id, "user_id": s.user_id, "title": s.title}


@router.post("/labs/{lab_id}/engagements")
def request(lab_id: str, body: RequestIn, db: DB, me: Human) -> dict:
    e = service.request(db, me, lab_id, body.group_id, body.goal, body.base_model, body.training_location)
    return service.engagement_dict(db, e)


@router.get("/engagements")
def mine(db: DB, me: Me) -> list[dict]:
    gids = [g.id for g in groups_of(db, me.user_id)]
    rows = list(db.execute(select(Engagement).where(Engagement.group_id.in_(gids))).scalars()) if gids else []
    staff_labs = [s.lab_id for s in db.execute(select(LabStaff).where(LabStaff.user_id == me.user_id)).scalars()]
    if staff_labs and (service.STAFF_ROLE in me.roles or me.is_admin):
        rows += [e for e in db.execute(select(Engagement).where(Engagement.lab_id.in_(staff_labs))).scalars()
                 if e not in rows]
    return [service.engagement_dict(db, e) for e in rows]


@router.get("/engagements/{eid}")
def get(eid: str, db: DB, me: Me) -> dict:
    return service.engagement_dict(db, service.get_engagement(db, me, eid))


@router.post("/engagements/{eid}/scope")
def scope(eid: str, body: ScopeIn, db: DB, me: Human) -> dict:
    e = service.get_engagement(db, me, eid)
    return service.engagement_dict(db, service.scope(db, me, e, body.milestones, body.acceptance_exam_id,
                                                     body.acceptance_threshold, body.price_minor, body.currency))


@router.post("/engagements/{eid}/agree")
def agree(eid: str, db: DB, me: Human) -> dict:
    return service.engagement_dict(db, service.agree(db, me, service.get_engagement(db, me, eid)))


@router.post("/engagements/{eid}/sources")
def add_source(eid: str, body: SourceIn, db: DB, me: Human) -> dict:
    s = service.add_source(db, me, service.get_engagement(db, me, eid), body.descriptor, body.licence,
                           body.consent_basis, body.sha256)
    return {"id": s.id, "descriptor": s.descriptor, "licence": s.licence, "consent": s.consent}


@router.post("/engagements/{eid}/cards")
def add_card(eid: str, body: CardIn, db: DB, me: Me) -> dict:
    c = service.add_card(db, me, service.get_engagement(db, me, eid), body.kind, body.content)
    return {"id": c.id, "kind": c.kind, "version": c.version}


@router.post("/engagements/{eid}/jobs")
def submit_job(eid: str, body: JobIn, db: DB, me: Human) -> dict:
    j = service.submit_job(db, me, service.get_engagement(db, me, eid), body.spec)
    return {"id": j.id, "spec": j.spec, "estimate": j.estimate, "status": j.status, "backend_ref": j.backend_ref,
            "result": j.result}


@router.post("/engagements/{eid}/evals")
def record_eval(eid: str, body: EvalIn, db: DB, me: Me) -> dict:
    v = service.record_eval(db, me, service.get_engagement(db, me, eid), body.run_id)
    return {"run_id": v.run_id, "score": v.score, "passed": v.passed}


@router.post("/engagements/{eid}/handover")
def handover(eid: str, body: HandoverIn, db: DB, me: Human) -> dict:
    h = service.handover(db, me, service.get_engagement(db, me, eid), body.weights_sha256, body.note)
    return {"weights_sha256": h.weights_sha256, "owners": h.owners, "ip_title_id": h.ip_title_id}
