"""GET /v1/search: one search box for members."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_member_human
from agora.core.db import get_db

from . import service

router = APIRouter(prefix="/search", tags=["search"])

SearchType = Literal["all", "people", "groups", "posts", "papers", "messages"]


@router.get("")
def search(q: str = Query("", max_length=500), type: SearchType = "all", limit: int = Query(20, ge=1, le=50),
           p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    if not service.allow(db, p.user_id):
        raise HTTPException(status_code=429, detail="You are searching very fast. Wait a moment and try again.")
    return service.search(db, p.user_id, q, type, limit)
