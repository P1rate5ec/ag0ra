"""Shared helpers: lazy cross-module calls, access checks, canonical hashing."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import Forbidden, NotFound
from agora.core.models import User

from .models import PubAuthor, PubManuscript

STATEMENT = ("Posting a preprint or a review on Agora is open publication, not a patent, not legal advice and not "
             "a peer-review guarantee. Agora is not (yet) an indexed publisher.")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha(obj: Any) -> str:
    return sha256_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str))


def get_manuscript(db: Session, manuscript_id: str) -> PubManuscript:
    ms = db.get(PubManuscript, manuscript_id)
    if ms is None:
        raise NotFound("manuscript not found")
    return ms


def require_group_member(db: Session, ms: PubManuscript, user_id: str) -> None:
    """Non-members get 404 (no existence leak)."""
    if not groups.is_member(db, ms.group_id, user_id):
        raise NotFound("manuscript not found")


def authors_of(db: Session, manuscript_id: str) -> list[PubAuthor]:
    return list(db.execute(select(PubAuthor).where(PubAuthor.manuscript_id == manuscript_id)
                           .order_by(PubAuthor.position)).scalars())


def author_ids(db: Session, manuscript_id: str) -> set[str]:
    return {a.user_id for a in authors_of(db, manuscript_id)}


def require_author(db: Session, ms: PubManuscript, user_id: str) -> PubAuthor:
    a = next((x for x in authors_of(db, ms.id) if x.user_id == user_id), None)
    if a is None:
        raise Forbidden("only a listed author can do this")
    return a


def user_name(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return (u.display_name if u else "") or "Unknown"


def seal(db: Session, owner_id: str, sha: str, kind: str, meta: dict[str, Any]) -> str | None:
    """Seal a hash via seal.api; None when the seal module is unavailable."""
    try:
        from agora.modules.seal import api as seal_api

        return seal_api.seal_hash(db, owner_id, sha, kind, meta)["seal_id"]
    except ImportError:
        return None


def seal_time(db: Session, seal_id: str | None) -> str | None:
    if not seal_id:
        return None
    try:
        from agora.modules.seal import api as seal_api

        s = seal_api.get_seal(db, seal_id)
        return (s or {}).get("timestamp", {}).get("at") if s else None
    except ImportError:
        return None
