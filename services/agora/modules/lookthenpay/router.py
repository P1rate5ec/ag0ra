"""Look, Then Pay routes (flag AGORA_FLAG_LOOKTHENPAY, off by default: needs payments-lawyer + Stripe review)."""
from __future__ import annotations

import base64
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.modules.account.api import AdultHuman

from . import service


def _enabled() -> None:
    if os.environ.get("AGORA_FLAG_LOOKTHENPAY", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/lookthenpay", tags=["lookthenpay"], dependencies=[Depends(_enabled)])
Human = Annotated[Principal, Depends(require_human)]
Anyone = Annotated[Principal, Depends(get_principal)]
DB = Annotated[Session, Depends(get_db)]
NOTICE = ("Agora never holds the money (card: payment on acceptance at the processor) and never sees the data: "
          "the check reports pass/fail per promised property only. A passed check is not a warranty of rights.")


class ListingIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    descriptor: dict = Field(default_factory=dict)
    assertions: list[dict] = Field(min_length=1)
    artifact_sha256: str
    price_minor: int = Field(gt=0)
    currency: str = "USD"


class DepositIn(BaseModel):
    key_b64: str
    ciphertext_location: str = ""
    arbiter_id: str | None = None


@router.post("/listings")
def create_listing(body: ListingIn, p: AdultHuman, db: DB) -> dict:
    row = service.create_listing(db, p.user_id, body.title, body.descriptor, body.assertions,
                                 body.artifact_sha256.lower(), body.price_minor, body.currency)
    return {**service.listing_dict(row), "notice": NOTICE}


@router.get("/listings/{listing_id}")
def get_listing(listing_id: str, p: Anyone, db: DB) -> dict:
    return service.listing_dict(service.get_listing(db, listing_id))


@router.post("/listings/{listing_id}/withdraw")
def withdraw(listing_id: str, p: Human, db: DB) -> dict:
    return service.listing_dict(service.withdraw(db, listing_id, p.user_id))


@router.post("/listings/{listing_id}/purchase")
def purchase(listing_id: str, p: AdultHuman, db: DB) -> dict:
    return {**service.to_dict(service.start_purchase(db, listing_id, p.user_id)), "notice": NOTICE}


@router.get("/purchases/{purchase_id}")
def get_purchase(purchase_id: str, p: Anyone, db: DB) -> dict:
    return service.to_dict(service.get_purchase(db, purchase_id, p.user_id))


@router.post("/purchases/{purchase_id}/deposit")
def deposit(purchase_id: str, body: DepositIn, p: AdultHuman, db: DB) -> dict:
    return service.to_dict(service.deposit(db, purchase_id, p.user_id, body.key_b64, body.ciphertext_location,
                                           body.arbiter_id))


@router.post("/purchases/{purchase_id}/artifact")
async def place_artifact(purchase_id: str, request: Request, p: AdultHuman, db: DB) -> dict:
    """Raw body = the artifact bytes (seller only; must hash to the listing's sha256). Sealed ground only."""
    return service.place_artifact(db, purchase_id, p.user_id, await request.body())


@router.post("/purchases/{purchase_id}/fund")
def fund(purchase_id: str, p: AdultHuman, db: DB) -> dict:
    return service.fund(db, purchase_id, p.user_id)


@router.post("/purchases/{purchase_id}/check")
def check(purchase_id: str, p: AdultHuman, db: DB) -> dict:
    """Runs the check that pays the seller or refunds the buyer: a human only (review round 2, finding 6)."""
    return service.to_dict(service.run_check(db, purchase_id, p.user_id))


@router.post("/purchases/{purchase_id}/abandon")
def abandon(purchase_id: str, p: AdultHuman, db: DB) -> dict:
    return service.to_dict(service.abandon(db, purchase_id, p.user_id))


@router.get("/purchases/{purchase_id}/key")
def key(purchase_id: str, p: Human, db: DB) -> dict:
    return {"key_b64": base64.b64encode(service.key_for_buyer(db, purchase_id, p.user_id)).decode()}
