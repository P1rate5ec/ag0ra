"""Blind Validation routes (flag AGORA_FLAG_BLINDVALIDATION, off by default: service agreements need legal review)."""
from __future__ import annotations

import base64
import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.modules.account.api import AdultHuman

from . import service


def _enabled() -> None:
    if os.environ.get("AGORA_FLAG_BLINDVALIDATION", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/blindvalidation", tags=["blindvalidation"], dependencies=[Depends(_enabled)])
Human = Annotated[Principal, Depends(require_human)]
Anyone = Annotated[Principal, Depends(get_principal)]
DB = Annotated[Session, Depends(get_db)]


class StudyIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    field: str = ""
    price_minor: int = Field(gt=0)
    currency: str = "USD"
    result_deadline: datetime | None = None


class PayloadIn(BaseModel):
    payload_b64: str


class LabIn(BaseModel):
    lab_id: str


class ResultIn(BaseModel):
    payload_b64: str
    protocol_sha256: str


@router.post("/studies")
def create(body: StudyIn, p: AdultHuman, db: DB) -> dict:
    s = service.create(db, p.user_id, body.title, body.field, body.price_minor, body.currency, body.result_deadline)
    return service.to_dict(s, p.user_id)


@router.get("/studies/{study_id}")
def get(study_id: str, p: Anyone, db: DB) -> dict:
    return service.to_dict(service.get_study(db, study_id, p.user_id), p.user_id)


@router.post("/studies/{study_id}/prediction")
def prediction(study_id: str, body: PayloadIn, p: Human, db: DB) -> dict:
    return service.to_dict(service.seal_prediction(db, study_id, p.user_id, body.payload_b64), p.user_id)


@router.post("/studies/{study_id}/lab")
def invite(study_id: str, body: LabIn, p: AdultHuman, db: DB) -> dict:
    return service.to_dict(service.invite_lab(db, study_id, p.user_id, body.lab_id), p.user_id)


@router.post("/studies/{study_id}/lab/accept")
def accept(study_id: str, p: AdultHuman, db: DB) -> dict:
    return service.to_dict(service.lab_accept(db, study_id, p.user_id), p.user_id)


@router.post("/studies/{study_id}/protocol")
def protocol(study_id: str, body: PayloadIn, p: Human, db: DB) -> dict:
    return service.to_dict(service.seal_protocol(db, study_id, p.user_id, body.payload_b64), p.user_id)


@router.get("/studies/{study_id}/protocol")
def read_protocol(study_id: str, p: Anyone, db: DB) -> dict:
    return {"protocol_b64": base64.b64encode(service.protocol_text(db, study_id, p.user_id)).decode()}


@router.post("/studies/{study_id}/protocol/agree")
def agree(study_id: str, p: Human, db: DB) -> dict:
    return service.to_dict(service.agree_protocol(db, study_id, p.user_id), p.user_id)


@router.post("/studies/{study_id}/fund")
def fund(study_id: str, p: AdultHuman, db: DB) -> dict:
    return service.fund(db, study_id, p.user_id)


@router.post("/studies/{study_id}/result")
def result(study_id: str, body: ResultIn, p: Human, db: DB) -> dict:
    s = service.submit_result(db, study_id, p.user_id, body.payload_b64, body.protocol_sha256)
    return service.to_dict(s, p.user_id)


@router.get("/studies/{study_id}/opened")
def opened(study_id: str, p: Anyone, db: DB) -> dict:
    return service.opened_payloads(db, study_id, p.user_id)


@router.post("/studies/{study_id}/publish")
def publish(study_id: str, p: Human, db: DB) -> dict:
    return service.to_dict(service.consent_publish(db, study_id, p.user_id), p.user_id)


@router.get("/public/{study_id}")
def public(study_id: str, p: Anyone, db: DB) -> dict:
    return service.public_record(db, study_id)
