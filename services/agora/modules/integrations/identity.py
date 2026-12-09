"""Self-service identity claim: a member pastes an ORCID iD or picks an OpenAlex author page, with NO ORCID sign-in.

Works come from OpenAlex only (never ORCID's API on this path). Nobody proved the member owns the identity, so the
connection and every work are stored and shown as unverified. Unverified works feed only the member's matching
vector, never co-authors or labels shown to others (see README). A member who signs in with (or verifies) the same
ORCID iD wins: other members' claims of it are removed (`service.supersede_claims`). One unverified identity per member
(service check plus a partial unique index).
All OpenAlex text (names, institutions, titles) is untrusted: it is returned as data only, never put in an LLM
system prompt, and the UI renders it as escaped text.
"""
from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ids, limits, service, settings
from .clients_more import get_client
from .models import IntegrationConnection

CLAIM_SOURCE = "openalex"
_limiter = limits.local  # kept for older tests; the bucket lives in limits.py (shared, per member)
orcid_checksum_ok = ids.orcid_checksum_ok
normalise_orcid = ids.normalise_orcid


def check_rate(user_id: str, app_state: Any = None) -> None:
    """One shared per-member bucket for search, claim and sync (limits.py); 429 beyond it."""
    try:
        limits.check(app_state, user_id)
    except limits.RateLimited as exc:
        raise service.IntegrationError(429, str(exc)) from exc


def normalise_identity(raw: str) -> str:
    """ORCID iD (checksum validated) or OpenAlex author id -> the canonical account id; 422 otherwise."""
    value = (raw or "").strip()
    found = ids.normalise_orcid(value) or ids.normalise_author(value)
    if found:
        return found
    raise service.IntegrationError(422, "enter a valid ORCID iD (0000-0000-0000-0000) or pick an author page")


def clean_query(q: str) -> str:
    q = re.sub(r"\s+", " ", (q or "")).strip()
    if len(q) < 2 or len(q) > 100 or any(ord(c) < 32 for c in q):
        raise service.IntegrationError(422, "type 2 to 100 characters of your name")
    return q


def search_authors(user_id: str, q: str, app_state: Any = None) -> list[dict[str, Any]]:
    check_rate(user_id, app_state)
    query = clean_query(q)
    try:
        client = get_client("openalex")
        assert client is not None
        return client.search_authors(query)
    except settings.IntegrationsConfigError as exc:
        raise service.IntegrationError(503, "research imports are not configured") from exc
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise service.IntegrationError(502, "OpenAlex did not respond usefully") from exc


def unverified_connections(db: Session, user_id: str) -> list[IntegrationConnection]:
    """The member's identity claims (unverified ORCID/OpenAlex connections; other sources are never claims)."""
    return list(db.execute(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.unverified.is_(True),
        IntegrationConnection.source.in_(service.CLAIM_SOURCES))).scalars())


def current_claim(db: Session, user_id: str) -> IntegrationConnection | None:
    rows = unverified_connections(db, user_id)
    return rows[0] if rows else None


def claim(db: Session, user_id: str, identity: str, display_name: str = "", app_state: Any = None) -> dict[str, Any]:
    """Connect OpenAlex to the claimed identity (the request is the member's explicit consent) and import its works.
    The answer is the same whether or not another member verified this identity (that must not be revealed here);
    a claim of a verified identity is kept out of everything else (service.superseded_sources)."""
    check_rate(user_id, app_state)
    account = normalise_identity(identity)
    conn = service.connect(db, user_id, CLAIM_SOURCE, True, account)  # 409 if a different unverified claim exists
    conn.display_name = re.sub(r"[\x00-\x1f]", " ", display_name or "").strip()[:200] if conn.unverified else ""
    count = service.sync(db, user_id, CLAIM_SOURCE)
    return {"claim": service.conn_dict(conn) | {"verified": service.is_verified(db, conn)}, "imported": count}


def remove_claim(db: Session, user_id: str) -> int:
    """Disconnect the unverified identity and delete everything imported from it."""
    deleted = 0
    for c in unverified_connections(db, user_id):
        deleted += service.disconnect(db, user_id, c.source)
    return deleted
