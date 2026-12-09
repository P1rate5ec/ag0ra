"""Routes for "Who Has This Data?". Catalogue and inbox routes check group membership; searchers see no names."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_adult_human, require_human, require_member_human
from agora.core.db import get_db

from . import service as svc

router = APIRouter(prefix="/datafinder", tags=["datafinder"])


class CardIn(BaseModel):
    modality: str = Field(min_length=1, max_length=100)
    organism: str = Field(default="", max_length=100)
    size_bucket: str
    conditions: list[str] = Field(default_factory=list, max_length=10)
    access_terms: str
    rights_status: str = "unclear"


class SearchIn(BaseModel):
    text: str = Field(min_length=3, max_length=2000)
    modality: str | None = Field(default=None, max_length=100)
    organism: str | None = Field(default=None, max_length=100)


class RequestIn(BaseModel):
    message: str = Field(default="", max_length=2000)


class DecideIn(BaseModel):
    reveal: bool


class DealIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    amount_minor: int = Field(gt=0)
    currency: str = "USD"


@router.post("/groups/{group_id}/cards")
def add_card(group_id: str, body: CardIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.add_card(db, group_id, p.user_id, body.modality, body.organism, body.size_bucket, body.conditions,
                        body.access_terms, body.rights_status)


@router.get("/groups/{group_id}/cards")
def cards(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_cards(db, group_id, p.user_id)


@router.delete("/cards/{card_id}")
def retire(card_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.retire_card(db, card_id, p.user_id)


@router.post("/search")
def search(body: SearchIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.search(db, p.user_id, body.text, body.modality, body.organism)


@router.post("/hits/{hit_id}/request")
def request(hit_id: str, body: RequestIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.request(db, hit_id, p.user_id, body.message)


@router.get("/requests")
def my_requests(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_requests(db, p.user_id)


@router.get("/groups/{group_id}/requests")
def inbox(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.inbox(db, group_id, p.user_id)


@router.post("/requests/{request_id}/decide")
def decide(request_id: str, body: DecideIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.decide(db, request_id, p.user_id, body.reveal)


@router.post("/requests/{request_id}/deal")
def deal(request_id: str, body: DealIn, p: Principal = Depends(require_adult_human), db: Session = Depends(get_db)) -> dict:
    return svc.propose_deal(db, request_id, p.user_id, body.title, body.amount_minor, body.currency)
