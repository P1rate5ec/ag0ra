from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import service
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
    return {"sources": sorted(SOURCES), "connections": [service.conn_dict(c) for c in conns]}


@router.get("/works")
def my_works(source: str | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [service.work_dict(w) for w in service.list_works(db, p.user_id, source)]


@router.post("/{source}/connect")
def connect(source: str, body: ConnectIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.conn_dict(_wrap(service.connect, db, p.user_id, source, body.consent, body.account_id))


@router.post("/{source}/sync")
def sync(source: str, body: SyncIn | None = None, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    body = body or SyncIn()
    count = _wrap(service.sync, db, p.user_id, source, body.secret, body.dois)
    return {"source": source, "count": count}


@router.delete("/{source}")
def disconnect(source: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"source": source, "deleted_works": _wrap(service.disconnect, db, p.user_id, source)}
