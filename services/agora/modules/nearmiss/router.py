from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import service as svc
from .models import NMCircle

router = APIRouter(prefix="/nearmiss", tags=["nearmiss"])


class CircleIn(BaseModel):
    group_id: str
    name: str = Field(max_length=120)
    group_ids: list[str] = Field(default_factory=list, max_length=100)


class ReportIn(BaseModel):
    group_id: str
    title: str = Field(max_length=300)
    asked: str = Field(max_length=4000)
    did_wrong: str = Field(max_length=4000)
    why_mattered: str = Field(default="", max_length=4000)
    severity: str
    environment: str = Field(default="", max_length=300)
    checklist: dict[str, bool]
    test: dict[str, Any]
    audience: dict[str, Any]


class ResultIn(BaseModel):
    group_id: str
    passed: bool


@router.get("/config")
def config(p: Principal = Depends(get_principal)) -> dict:
    return {"k": svc.min_teams(), "give_to_get": svc.give_to_get(), "checklist": list(svc.CHECKLIST),
            "severities": list(svc.SEVERITIES), "test_schema": svc.SCHEMA}


@router.post("/circles", status_code=201)
def circle(body: CircleIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c = svc.create_circle(db, p.user_id, body.group_id, body.name, body.group_ids)
    return {"id": c.id, "name": c.name, "group_ids": c.group_ids}


@router.get("/circles")
def circles(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    groups.require_member(db, group_id, p.user_id)
    rows = db.execute(select(NMCircle).where(NMCircle.owner_group_id == group_id)).scalars()
    return [{"id": c.id, "name": c.name, "group_ids": c.group_ids} for c in rows]


@router.post("/reports", status_code=201)
def file(body: ReportIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    r, counts = svc.file_report(db, p.user_id, body.group_id, body.model_dump())
    return {"id": r.id, "scrubbed": {"title": r.title, "asked": r.asked, "did_wrong": r.did_wrong,
            "why_mattered": r.why_mattered, "environment": r.environment}, "redactions": counts, "test": r.test,
            "audience": r.audience, "pool": svc.pools(db, p.user_id, r.group_id)}


@router.get("/reports/mine")
def mine(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_reports(db, p.user_id, group_id)


@router.delete("/reports/{report_id}", status_code=204)
def withdraw(report_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    svc.withdraw(db, p.user_id, report_id)


@router.get("/pools")
def pools(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.pools(db, p.user_id, group_id)


@router.get("/tests")
def tests(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.browse(db, p.user_id, group_id)


@router.get("/tests/{test_id}")
def test(test_id: str, group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.get_test(db, p.user_id, group_id, test_id)


@router.post("/tests/{test_id}/results", status_code=201)
def result(test_id: str, body: ResultIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    r = svc.report_result(db, p.user_id, body.group_id, test_id, body.passed)
    return {"test_id": r.report_id, "passed": r.passed}
