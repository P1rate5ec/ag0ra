from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db

from . import identity, service
from .clients_more import SOURCES
from .models import IntegrationConnection

router = APIRouter(prefix="/integrations", tags=["integrations"])


class ConnectIn(BaseModel):
    consent: bool = False
    account_id: str | None = Field(default=None, max_length=500)


class SyncIn(BaseModel):
    # Zotero API key / GitHub token: used for this call only, never stored or logged.
    secret: str = Field(default="", max_length=200, repr=False)
    dois: list[str] = Field(default_factory=list, max_length=100)  # crossref only


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except service.IntegrationError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.get("")
def my_connections(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    conns = db.execute(select(IntegrationConnection).where(IntegrationConnection.user_id == p.user_id)).scalars()
    return {"sources": sorted(SOURCES),
            "connections": [service.conn_dict(c) | {"verified": service.is_verified(db, c)} for c in conns]}


class VerifiedImportIn(BaseModel):
    sources: list[str] = Field(default_factory=lambda: ["orcid", "openalex"], max_length=2)


@router.get("/verified")
def verified(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    """Can this member import verified works (did they sign in with ORCID)? The iD itself is their own data."""
    orcid = service.verified_orcid(db, p.user_id)
    return {"available": bool(orcid), "orcid": orcid, "sources": list(service.VERIFIED_SOURCES)}


@router.post("/verified-import")
def verified_import(request: Request, body: VerifiedImportIn | None = None, p: Principal = Depends(require_human),
                    db: Session = Depends(get_db)) -> dict:
    _wrap(identity.check_rate, p.user_id, request.app.state)
    return _wrap(service.import_verified, db, p.user_id, (body or VerifiedImportIn()).sources)


class ClaimIn(BaseModel):
    consent: bool = False
    identity: str = Field(max_length=200)  # ORCID iD (pasted) or OpenAlex author id (picked from the search)
    display_name: str = Field(default="", max_length=200)  # the picked page's name, shown back to the member only


@router.get("/identity/search")
def identity_search(request: Request, q: str = Query(max_length=200), p: Principal = Depends(require_member_human)) -> dict:
    """Search OpenAlex authors by name so the member can pick their page. Results are untrusted third-party text."""
    return {"results": _wrap(identity.search_authors, p.user_id, q, request.app.state)}


@router.get("/identity")
def my_identity(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    c = identity.current_claim(db, p.user_id)
    return {"claim": service.conn_dict(c) | {"verified": False} if c else None}


@router.post("/identity/claim")
def identity_claim(request: Request, body: ClaimIn, p: Principal = Depends(require_member_human),
                   db: Session = Depends(get_db)) -> dict:
    """Import works for a pasted ORCID iD or a picked author page, through OpenAlex only. Always UNVERIFIED."""
    if not body.consent:
        raise HTTPException(status_code=400, detail="explicit consent is required before importing")
    return _wrap(identity.claim, db, p.user_id, body.identity, body.display_name, request.app.state)


@router.delete("/identity")
def identity_remove(p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return {"deleted_works": identity.remove_claim(db, p.user_id)}


@router.get("/works")
def my_works(source: str | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    conns = db.execute(select(IntegrationConnection).where(IntegrationConnection.user_id == p.user_id)).scalars()
    verified = {c.source for c in conns if service.is_verified(db, c)}
    return [service.work_dict(w) | {"verified": w.source in verified} for w in service.list_works(db, p.user_id, source)]


@router.post("/{source}/connect")
def connect(source: str, body: ConnectIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.conn_dict(_wrap(service.connect, db, p.user_id, source, body.consent, body.account_id))


@router.post("/{source}/sync")
def sync(request: Request, source: str, body: SyncIn | None = None, p: Principal = Depends(require_human),
         db: Session = Depends(get_db)) -> dict:
    body = body or SyncIn()
    _wrap(service.check_source, source)
    _wrap(identity.check_rate, p.user_id, request.app.state)  # shared per-member bucket (+ daily cap in service.sync)
    count = _wrap(service.sync, db, p.user_id, source, body.secret, body.dois)
    return {"source": source, "count": count}


@router.delete("/{source}")
def disconnect(source: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"source": source, "deleted_works": _wrap(service.disconnect, db, p.user_id, source)}
