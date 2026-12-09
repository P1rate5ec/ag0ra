"""Functions other modules may call (agreed names in CLAUDE.md)."""
from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from agora.core.db import cosine

from . import fingerprint as _fp
from . import service as _service
from .models import Collision, CollisionOptIn, Fingerprint, Outcome, Saved


def refresh_fingerprint(db: Session, user_id: str) -> None:
    _fp.refresh(db, user_id)


def fingerprint_vector(db: Session, user_id: str) -> list[float] | None:
    fp = _fp.get_fingerprint(db, user_id)
    return list(fp.vector) if fp is not None and fp.vector else None


def similarity(db: Session, a: str, b: str) -> float:
    va, vb = fingerprint_vector(db, a), fingerprint_vector(db, b)
    return cosine(va, vb) if va and vb else 0.0


def search_people(db: Session, text: str, exclude_user_ids=(), limit: int = 20, viewer_id: str | None = None,
                  basis: str | None = None) -> list[dict]:
    """[{user_id, score, why}] best first; only active human users with a fingerprint. Pass `viewer_id` (the asker):
    younger members are then shown only to other younger members and to adults who share a group with them; without
    it younger members are left out. With a viewer, candidates come from public fields only (typed queries cannot
    probe hidden fields); pass basis="matching" for queries built from the viewer's own profile. `why` names only
    what the viewer may see (audit N4)."""
    return _service.search_people(db, text, exclude_user_ids=exclude_user_ids, limit=limit, viewer_id=viewer_id,
                                  basis=basis)


def reindex_stale(db: Session, limit: int = 200) -> dict:
    """Job: rebuild fingerprints made by an older index version (audit N4 removed private fields and added the
    public vector; this re-indexes existing rows in batches after deploy)."""
    rows = db.execute(select(Fingerprint.user_id).where(Fingerprint.index_version < _fp.INDEX_VERSION)
                      .limit(limit)).scalars().all()
    for uid in rows:
        _fp.refresh(db, uid)
    return {"reindexed": len(rows)}


PERIODIC_JOBS = [("matching.reindex_stale", reindex_stale, 600)]


def fields_of(db: Session, user_id: str) -> set[str]:
    fp = _fp.get_fingerprint(db, user_id)
    return set(fp.fields or []) if fp is not None else set()


def export_user_data(db: Session, user_id: str) -> dict:
    """Everything matching stores about a person (GDPR export). The raw vector is omitted (derived data)."""
    fp = _fp.get_fingerprint(db, user_id)
    outcomes = db.execute(select(Outcome).where(Outcome.user_id == user_id)).scalars().all()
    saved = db.execute(select(Saved).where(Saved.user_id == user_id)).scalars().all()
    optin = db.execute(select(CollisionOptIn).where(CollisionOptIn.user_id == user_id)).scalar_one_or_none()
    cols = db.execute(
        select(Collision).where(or_(Collision.user_a == user_id, Collision.user_b == user_id))
    ).scalars().all()
    return {
        "fingerprint": None if fp is None else {
            k: getattr(fp, k) for k in
            ("fields", "methods", "topics", "keywords", "goals", "languages", "career_stage", "n_works")
        },
        "outcomes": [{"other_id": o.other_id, "kind": o.kind, "at": o.created_at.isoformat()} for o in outcomes],
        "saved": [s.other_id for s in saved],
        "collision_opt_in": bool(optin and optin.opted_in),
        "collisions": [
            {"week": c.week, "other_id": c.user_b if c.user_a == user_id else c.user_a, "bridge": c.bridge}
            for c in cols
        ],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    _fp.delete_for(db, user_id)
    db.execute(delete(Outcome).where(or_(Outcome.user_id == user_id, Outcome.other_id == user_id)))
    db.execute(delete(Saved).where(or_(Saved.user_id == user_id, Saved.other_id == user_id)))
    db.execute(delete(CollisionOptIn).where(CollisionOptIn.user_id == user_id))
    db.execute(delete(Collision).where(or_(Collision.user_a == user_id, Collision.user_b == user_id)))
    db.flush()
