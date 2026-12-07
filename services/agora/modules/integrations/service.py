from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import User

from .clients_more import SOURCES, get_client
from .models import IntegrationConnection, IntegrationWork

WORK_COLS = ("source", "external_id", "doi", "title", "abstract", "year", "topics", "coauthor_keys", "cited_by_count", "url")


class IntegrationError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def check_source(source: str) -> None:
    if source not in SOURCES:
        raise IntegrationError(404, f"unknown source {source}")


def get_connection(db: Session, user_id: str, source: str) -> IntegrationConnection | None:
    return db.execute(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.source == source)).scalar_one_or_none()


def default_account(db: Session, user_id: str, source: str) -> str:
    user = db.get(User, user_id)
    if source in ("orcid", "openalex") and user and user.orcid:
        return user.orcid
    return ""


def connect(db: Session, user_id: str, source: str, consent: bool, account_id: str | None) -> IntegrationConnection:
    """Records explicit consent. Nothing is fetched until `sync`."""
    check_source(source)
    if not consent:
        raise IntegrationError(400, "explicit consent is required before connecting a source")
    account = (account_id or "").strip() or default_account(db, user_id, source)
    if source == "google_scholar":
        if not re.match(r"^https://scholar\.google\.[a-z.]+/citations\?", account):
            raise IntegrationError(422, "give your public Google Scholar profile URL (https://scholar.google.com/citations?user=...)")
    elif source != "crossref" and not account:
        raise IntegrationError(422, "account_id is required for this source")
    if len(account) > 500 or any(c in account for c in "\r\n\x00"):
        raise IntegrationError(422, "invalid account_id")
    conn = get_connection(db, user_id, source)
    if conn is None:
        conn = IntegrationConnection(user_id=user_id, source=source)
        db.add(conn)
    conn.account_id, conn.status, conn.consent_at, conn.last_error = account, "connected", utcnow(), ""
    db.flush()
    return conn


def sync(db: Session, user_id: str, source: str, secret: str = "", dois: list[str] | None = None) -> int:
    """Import works from the source. `secret` (Zotero key / GitHub token) is used for this call only, never stored."""
    check_source(source)
    conn = get_connection(db, user_id, source)
    if conn is None or conn.status not in ("connected", "error"):
        raise IntegrationError(409, "connect this source (and consent) before syncing")
    if source == "google_scholar":  # link only: no scraping, nothing to import
        conn.last_sync = utcnow()
        return 0
    kw: dict[str, Any] = {}
    if secret and source == "zotero":
        kw["api_key"] = secret
    elif secret and source == "github":
        kw["token"] = secret
    client = get_client(source, **kw)
    assert client is not None
    try:
        items = client.fetch_works(conn.account_id, dois=dois or [])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        conn.status, conn.last_error = "error", type(exc).__name__
        db.flush()
        raise IntegrationError(502, f"{source} did not respond usefully") from exc
    existing = {w.external_id: w for w in db.execute(select(IntegrationWork).where(
        IntegrationWork.user_id == user_id, IntegrationWork.source == source)).scalars()}
    count = 0
    for it in items:
        ext = str(it.get("external_id") or it.get("doi") or "")[:300]
        if not ext or not it.get("title"):
            continue
        row = existing.get(ext)
        if row is None:
            row = IntegrationWork(user_id=user_id, source=source, external_id=ext)
            db.add(row)
            existing[ext] = row
        for col in WORK_COLS[2:] + ("references",):
            if col in it:
                setattr(row, col, it[col])
        count += 1
    conn.status, conn.last_error, conn.last_sync = "connected", "", utcnow()
    db.flush()
    events.publish(db, "integrations.synced", {"user_id": user_id, "source": source, "count": count})
    return count


def disconnect(db: Session, user_id: str, source: str) -> int:
    """Deletes the connection and every work imported from this source."""
    check_source(source)
    res = db.execute(delete(IntegrationWork).where(IntegrationWork.user_id == user_id, IntegrationWork.source == source))
    db.execute(delete(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.source == source))
    db.flush()
    return res.rowcount or 0


def delete_all(db: Session, user_id: str) -> None:
    db.execute(delete(IntegrationWork).where(IntegrationWork.user_id == user_id))
    db.execute(delete(IntegrationConnection).where(IntegrationConnection.user_id == user_id))
    db.flush()


def work_dict(w: IntegrationWork) -> dict[str, Any]:
    return {"id": w.id, "source": w.source, "external_id": w.external_id, "doi": w.doi, "title": w.title,
            "abstract": w.abstract, "year": w.year, "topics": w.topics or [], "coauthor_keys": w.coauthor_keys or [],
            "cited_by_count": w.cited_by_count, "url": w.url}


def conn_dict(c: IntegrationConnection) -> dict[str, Any]:
    return {"source": c.source, "status": c.status, "account_id": c.account_id, "consent_at": c.consent_at,
            "last_sync": c.last_sync}


def list_works(db: Session, user_id: str, source: str | None = None) -> list[IntegrationWork]:
    q = select(IntegrationWork).where(IntegrationWork.user_id == user_id)
    if source:
        q = q.where(IntegrationWork.source == source)
    return list(db.execute(q.order_by(IntegrationWork.year.desc().nullslast(), IntegrationWork.title)).scalars())
