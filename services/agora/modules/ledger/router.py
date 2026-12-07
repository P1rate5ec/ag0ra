"""Ledger routes. Members only; AI agents cannot sign, log or review on their own (require_human)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import agreements as ag
from . import contributions as co
from . import credit

router = APIRouter(prefix="/ledger", tags=["ledger"])


class AgreementIn(BaseModel):
    group_id: str
    title: str = "Collaboration agreement"
    sections: dict[str, str] | None = None
    authorship_order: list[str] | None = None


class DraftIn(BaseModel):
    sections: dict[str, str] | None = None
    authorship_order: list[str] | None = None
    change_note: str | None = None


class AmendIn(BaseModel):
    change_note: str = ""


class SignIn(BaseModel):
    version: int | None = None


class ContributionIn(BaseModel):
    group_id: str
    subject_id: str
    kind: str
    description: str = Field(default="", max_length=4000)
    links: list[str] = []
    hashes: list[str] = []
    date: dt.date | None = None
    corrects_id: str | None = None
    credit_roles: list[str] = []


class ReviewIn(BaseModel):
    verdict: str
    note: str = ""


class MappingIn(BaseModel):
    roles: list[str]


@router.get("/agreements/template")
def get_template(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    return ag.template()


@router.post("/agreements", status_code=201)
def create_agreement(body: AgreementIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    a = ag.create_agreement(db, body.group_id, p.user_id, body.title, body.sections, body.authorship_order)
    return ag.agreement_dict(db, a)


@router.get("/groups/{group_id}/agreements")
def list_agreements(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return [ag.agreement_dict(db, a) for a in ag.agreements_for_group(db, group_id)]


@router.get("/agreements/{agreement_id}")
def get_agreement(agreement_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))


@router.patch("/agreements/{agreement_id}")
def edit(agreement_id: str, body: DraftIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ag.edit_draft(db, agreement_id, p.user_id, body.sections, body.authorship_order, body.change_note)
    return ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))


@router.post("/agreements/{agreement_id}/amend")
def amend(agreement_id: str, body: AmendIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ag.amend(db, agreement_id, p.user_id, body.change_note)
    return ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))


@router.post("/agreements/{agreement_id}/propose")
def propose(agreement_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ag.propose(db, agreement_id, p.user_id)
    return ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))


@router.post("/agreements/{agreement_id}/withdraw")
def withdraw(agreement_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ag.withdraw(db, agreement_id, p.user_id)
    return ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))


@router.post("/agreements/{agreement_id}/sign")
def sign(agreement_id: str, body: SignIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    res = ag.sign(db, agreement_id, p.user_id, body.version)
    return {**res, "agreement": ag.agreement_dict(db, ag.get_agreement(db, agreement_id, p.user_id))}


@router.post("/agreements/{agreement_id}/end")
def end(agreement_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return ag.agreement_dict(db, ag.end(db, agreement_id, p.user_id))


@router.post("/contributions", status_code=201)
def log(body: ContributionIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    c = co.log_contribution(db, body.group_id, body.subject_id, p.user_id, body.kind, body.description, body.links,
                            body.hashes, body.date, body.corrects_id, body.credit_roles)
    return next(e for e in co.entries(db, c.group_id, c.subject_id) if e["id"] == c.id)


@router.get("/groups/{group_id}/contributions")
def list_contributions(group_id: str, subject_id: str | None = None, user_id: str | None = None,
                       p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return co.entries(db, group_id, subject_id, user_id)


@router.get("/groups/{group_id}/summary")
def get_summary(group_id: str, subject_id: str | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return co.summary(db, group_id, subject_id)


@router.post("/contributions/{contribution_id}/review", status_code=201)
def review(contribution_id: str, body: ReviewIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    r = co.review(db, contribution_id, p.user_id, body.verdict, body.note)
    return {"contribution_id": r.contribution_id, "verdict": r.verdict}


@router.get("/groups/{group_id}/credit/{subject_id}")
def credit_export(group_id: str, subject_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return credit.credit_statement(db, group_id, subject_id)


@router.get("/groups/{group_id}/credit-mapping")
def get_mapping(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    return {"roles": credit.CREDIT_ROLES, "mapping": credit.mapping_for(db, group_id)}


@router.put("/groups/{group_id}/credit-mapping/{kind}")
def put_mapping(group_id: str, kind: str, body: MappingIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    groups.require_group_admin(db, group_id, p.user_id)
    return {"mapping": credit.set_mapping(db, group_id, kind, body.roles)}
