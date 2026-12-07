"""Routes under /v1/passport."""
from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import allowance, service, signing

router = APIRouter(prefix="/passport", tags=["passport"])


class AllowanceIn(BaseModel):
    per_tx_minor: int = Field(ge=0)
    per_day_minor: int = Field(ge=0)
    per_month_minor: int = Field(ge=0)
    purposes: list[str] = []
    counterparties: list[str] | None = None
    currency: str = "CAD"
    enabled: bool = True


class TermsIn(BaseModel):
    offers: list[dict[str, Any]]


class PrefsIn(BaseModel):
    owner_display: str


class VerifyIn(BaseModel):
    passport: dict[str, Any]


@router.get("/keys")
def keys() -> dict:
    return signing.public_key_info()


@router.post("/verify")
def verify(body: VerifyIn) -> dict:
    return {"valid": signing.verify(body.passport)}


@router.get("/terms/{kind}/{subject_id}")
def terms(kind: str, subject_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    from agora.modules.moderation import api as mod

    t = service.get_terms(db, kind, subject_id) if kind in ("user", "group") else None
    if t is None or (kind == "user" and mod.is_blocked(db, p.user_id, subject_id)):
        raise NotFound("no standing terms")
    return t


@router.put("/terms/{kind}/{subject_id}")
def put_terms(kind: str, subject_id: str, body: TermsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.publish_terms(db, p.user_id, kind, subject_id, body.offers)


@router.delete("/terms/{kind}/{subject_id}", status_code=204)
def delete_terms(kind: str, subject_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    service.withdraw_terms(db, p.user_id, kind, subject_id)


@router.put("/agents/{agent_id}/allowance")
def put_allowance(agent_id: str, body: AllowanceIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    allowance.set_allowance(db, p.user_id, agent_id, **body.model_dump())
    return allowance.get_allowance(db, p.user_id, agent_id) or {}


@router.get("/agents/{agent_id}/allowance")
def get_allowance(agent_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    a = allowance.get_allowance(db, p.user_id, agent_id)
    if a is None:
        raise NotFound("no allowance set")
    return a


@router.put("/agents/{agent_id}/prefs")
def put_prefs(agent_id: str, body: PrefsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"owner_display": service.set_owner_display(db, p.user_id, agent_id, body.owner_display).owner_display}


@router.get("/agents/{agent_id}/groups")
def my_groups(agent_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return service.owner_groups(db, p.user_id, agent_id)


@router.get("/{agent_id}", response_model=None)
def passport(agent_id: str, format: str = "json", db: Session = Depends(get_db)) -> Any:
    """Public. JSON by default; `?format=html` renders a readable page."""
    doc = service.build_passport(db, agent_id)
    if format != "html":
        return doc
    rows = "".join(f"<li>{html.escape(t['kind'])}: {html.escape(t['name'])} = {html.escape(t['result'])}</li>" for t in doc["tests_passed"])
    tr = doc["track_record"]
    page = (f"<!doctype html><title>Agent Passport</title><h1>{html.escape(doc['name'])} (AI agent)</h1>"
            f"<p>Status: {html.escape(doc['status'])}. Owner: {html.escape(doc['owner']['name'])}.</p>"
            f"<p>Permissions: {html.escape(', '.join(doc['permissions']['scopes']) or 'none')}</p>"
            f"<p>Actions {tr['actions']}, approvals granted {tr['approvals_granted']}, refused {tr['approvals_refused']}, "
            f"reports upheld {tr['reports_upheld']}</p><h2>Tests</h2><ul>{rows}</ul>"
            f"<p>Signed by Agora ({html.escape(doc['signature']['alg'])}). Verify the JSON version.</p>")
    return HTMLResponse(page)
