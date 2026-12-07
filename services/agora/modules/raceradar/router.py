"""Routes for Race Radar. Group routes check membership (admins register, retire and consent). No scores are exposed."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db

from . import service as svc

router = APIRouter(prefix="/raceradar", tags=["raceradar"])


class FingerprintIn(BaseModel):
    vector: list[float] = Field(max_length=4096)
    keyword_hashes: list[str] = Field(max_length=svc.MAX_KEYWORD_HASHES)
    categories: list[str] = Field(default_factory=list, max_length=5)
    label: str = Field(default="", max_length=80)
    blind: bool = False


class ConsentIn(BaseModel):
    agree: bool


@router.post("/groups/{group_id}/fingerprints")
def register(group_id: str, body: FingerprintIn, p: Principal = Depends(require_human),
             db: Session = Depends(get_db)) -> dict:
    return svc.register(db, group_id, p.user_id, body.vector, body.keyword_hashes, body.categories, body.label, body.blind)


@router.get("/groups/{group_id}/fingerprints")
def fingerprints(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_fingerprints(db, group_id, p.user_id)


@router.delete("/fingerprints/{fingerprint_id}")
def retire(fingerprint_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.retire(db, fingerprint_id, p.user_id)


@router.get("/groups/{group_id}/alerts")
def alerts(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.alerts(db, group_id, p.user_id)


@router.get("/groups/{group_id}/overlaps")
def overlaps(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.overlaps(db, group_id, p.user_id)


@router.post("/groups/{group_id}/overlaps/{overlap_id}/consent")
def consent(group_id: str, overlap_id: str, body: ConsentIn, p: Principal = Depends(require_human),
            db: Session = Depends(get_db)) -> dict:
    return svc.consent(db, overlap_id, group_id, p.user_id, body.agree)


@router.post("/admin/run-daily")
def run_daily(p: Principal = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return svc.run_daily(db)
