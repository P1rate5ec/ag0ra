"""If We Vanish routes (flag AGORA_FLAG_IFWEVANISH, off by default: release triggers need legal review)."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_adult_human
from agora.core.db import get_db

from . import service


def _enabled() -> None:
    if os.environ.get("AGORA_FLAG_IFWEVANISH", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/ifwevanish", tags=["ifwevanish"], dependencies=[Depends(_enabled)])
Human = Annotated[Principal, Depends(require_adult_human)]  # deposits are legal arrangements: 18+
Anyone = Annotated[Principal, Depends(get_principal)]
DB = Annotated[Session, Depends(get_db)]


class DepositIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    artifact_sha256: str
    key_b64: str
    ciphertext_location: dict = Field(default_factory=dict)
    release_agents: list[str] = Field(min_length=2)
    k: int = 2
    arbiter_id: str | None = None
    heartbeat_days: int = 30
    challenge_days: int = 14


class BeneficiaryIn(BaseModel):
    user_id: str
    licence_ref: str = ""
    active_until: datetime | None = None


class HeartbeatIn(BaseModel):
    sha256: str | None = None
    key_b64: str | None = None
    ciphertext_location: dict | None = None
    note: str = ""


class EvidenceIn(BaseModel):
    evidence: str = Field(min_length=1, max_length=2000)


@router.post("/deposits")
def create(body: DepositIn, p: Human, db: DB) -> dict:
    d = service.create_deposit(db, p.user_id, body.title, body.artifact_sha256, body.key_b64,
                               body.ciphertext_location, body.release_agents, body.k, body.arbiter_id,
                               body.heartbeat_days, body.challenge_days)
    return service.to_dict(db, d, p.user_id)


@router.get("/deposits/{deposit_id}")
def get(deposit_id: str, p: Anyone, db: DB) -> dict:
    return service.to_dict(db, service.get_deposit(db, deposit_id, p.user_id), p.user_id)


@router.post("/deposits/{deposit_id}/beneficiaries")
def add_beneficiary(deposit_id: str, body: BeneficiaryIn, p: Human, db: DB) -> dict:
    service.add_beneficiary(db, deposit_id, p.user_id, body.user_id, body.licence_ref, body.active_until)
    return service.to_dict(db, service.get_deposit(db, deposit_id), p.user_id)


@router.delete("/deposits/{deposit_id}/beneficiaries/{user_id}")
def end_licence(deposit_id: str, user_id: str, p: Human, db: DB) -> dict:
    service.end_licence(db, deposit_id, p.user_id, user_id)
    return service.to_dict(db, service.get_deposit(db, deposit_id), p.user_id)


@router.post("/deposits/{deposit_id}/heartbeat")
def heartbeat(deposit_id: str, body: HeartbeatIn, p: Anyone, db: DB) -> dict:
    """The company's heartbeat (its own agent may send it: it moves no money and releases nothing)."""
    d = service.heartbeat(db, deposit_id, p.user_id, body.sha256, body.key_b64, body.ciphertext_location, body.note)
    return service.to_dict(db, d, p.user_id)


@router.post("/deposits/{deposit_id}/dissolution")
def dissolution(deposit_id: str, body: EvidenceIn, p: Human, db: DB) -> dict:
    return service.to_dict(db, service.declare_dissolution(db, deposit_id, p.user_id, body.evidence), p.user_id)


@router.post("/deposits/{deposit_id}/breach")
def breach(deposit_id: str, body: EvidenceIn, p: Human, db: DB) -> dict:
    return service.to_dict(db, service.declare_breach(db, deposit_id, p.user_id, body.evidence), p.user_id)


@router.post("/deposits/{deposit_id}/breach/withdraw")
def withdraw_breach(deposit_id: str, p: Human, db: DB) -> dict:
    return service.to_dict(db, service.withdraw_breach(db, deposit_id, p.user_id), p.user_id)


@router.post("/deposits/{deposit_id}/approve-release")
def approve(deposit_id: str, p: Human, db: DB) -> dict:
    return service.to_dict(db, service.approve_release(db, deposit_id, p.user_id), p.user_id)


@router.get("/deposits/{deposit_id}/key")
def key(deposit_id: str, p: Human, db: DB) -> dict:
    return service.key_for(db, deposit_id, p.user_id)
