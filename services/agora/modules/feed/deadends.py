"""Dead Ends board: failed experiments and null results, private (connections only) or public."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.db import nearest
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.ids import utcnow

from .models import FeedDeadEnd

VIS = ("private", "public")


def _clean_methods(methods: list[str] | None) -> list[str]:
    return list(dict.fromkeys(m.strip().lower() for m in (methods or []) if m and m.strip()))[:20]


def _connections(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.requests.api import connections_of

        return set(connections_of(db, user_id))
    except Exception:  # noqa: BLE001
        return set()


def _blocked(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation.api import blocked_ids

        return set(blocked_ids(db, user_id))
    except Exception:  # noqa: BLE001
        return set()


def can_view(row: FeedDeadEnd, viewer_id: str, conns: set[str], blocked: set[str]) -> bool:
    if row.author_id == viewer_id:
        return True
    if row.author_id in blocked:
        return False
    return row.visibility == "public" or row.author_id in conns


def view(row: FeedDeadEnd) -> dict[str, Any]:
    return {"id": row.id, "author_id": row.author_id, "title": row.title, "body": row.body, "methods": row.methods,
            "visibility": row.visibility, "created_at": row.created_at}


def _embed(row: FeedDeadEnd) -> None:
    row.embedding = embed_one(f"{row.title}\n{row.body}\n{' '.join(row.methods or [])}")


def create(db: Session, author_id: str, title: str, body: str, methods: list[str] | None, visibility: str) -> FeedDeadEnd:
    if visibility not in VIS:
        raise BadRequest("visibility must be private or public")
    row = FeedDeadEnd(author_id=author_id, title=title.strip(), body=body, methods=_clean_methods(methods), visibility=visibility)
    _embed(row)
    db.add(row)
    db.flush()
    return row


def get(db: Session, viewer_id: str, dead_end_id: str) -> FeedDeadEnd:
    row = db.get(FeedDeadEnd, dead_end_id)
    if row is None or not can_view(row, viewer_id, _connections(db, viewer_id), _blocked(db, viewer_id)):
        raise NotFound("not found")
    return row


def update(db: Session, viewer_id: str, dead_end_id: str, **fields: Any) -> FeedDeadEnd:
    row = db.get(FeedDeadEnd, dead_end_id)
    if row is None:
        raise NotFound("not found")
    if row.author_id != viewer_id:
        raise Forbidden("only the author can edit")
    if fields.get("visibility") is not None:
        if fields["visibility"] not in VIS:
            raise BadRequest("visibility must be private or public")
        row.visibility = fields["visibility"]
    if fields.get("title") is not None:
        row.title = fields["title"].strip()
    if fields.get("body") is not None:
        row.body = fields["body"]
    if fields.get("methods") is not None:
        row.methods = _clean_methods(fields["methods"])
    row.updated_at = utcnow()
    _embed(row)
    db.flush()
    return row


def delete(db: Session, viewer_id: str, dead_end_id: str) -> None:
    row = db.get(FeedDeadEnd, dead_end_id)
    if row is None:
        raise NotFound("not found")
    if row.author_id != viewer_id:
        raise Forbidden("only the author can delete")
    db.delete(row)
    db.flush()


def search(db: Session, viewer_id: str, text: str = "", method: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    conns, blocked = _connections(db, viewer_id), _blocked(db, viewer_id)
    m = method.strip().lower() if method else None
    if text.strip():
        pairs = nearest(db, FeedDeadEnd, FeedDeadEnd.embedding, embed_one(text), k=500)
    else:
        rows = db.execute(select(FeedDeadEnd).order_by(FeedDeadEnd.created_at.desc()).limit(500)).scalars().all()
        pairs = [(r, 0.0) for r in rows]
    out = []
    for row, sim in pairs:
        if not can_view(row, viewer_id, conns, blocked) or (m and m not in (row.methods or [])):
            continue
        out.append({**view(row), "score": round(sim, 4)})
        if len(out) >= limit:
            break
    return out
