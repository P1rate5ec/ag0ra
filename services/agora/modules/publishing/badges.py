"""Badges with explicit, sealed evidence: peer reviewed on Agora, open data, open code, independently replicated."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest
from agora.core.ids import utcnow

from .common import author_ids, canonical_sha, get_manuscript, require_group_member, seal
from .models import PubBadge, PubManuscript, PubReview

OPEN_KINDS = {"open_data": "dataset", "open_code": "code"}
OPEN_LICENSES = {"CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0"}


def _upsert(db: Session, ms: PubManuscript, kind: str, evidence: dict[str, Any]) -> PubBadge | None:
    sha = canonical_sha(evidence)
    cur = db.execute(select(PubBadge).where(PubBadge.manuscript_id == ms.id, PubBadge.kind == kind)
                     .order_by(PubBadge.created_at.desc())).scalars().first()
    if cur is not None and cur.evidence_sha256 == sha:
        return cur
    b = PubBadge(manuscript_id=ms.id, kind=kind, evidence=evidence, evidence_sha256=sha)
    b.seal_id = seal(db, ms.created_by, sha, "publishing_badge", {"manuscript_id": ms.id, "badge": kind})
    db.add(b)
    db.flush()
    return b


def claim_open(db: Session, ms: PubManuscript, user_id: str, kind: str, url: str, sha256: str = "",
               ip_record_id: str | None = None) -> PubBadge:
    """Open data / open code. Evidence must be an IP-registry record that is public, openly licensed and owned by
    an author (checked via `ipregistry.api`); if the registry is unavailable, a URL plus content hash is stored and
    flagged `registry_checked: false`."""
    require_group_member(db, ms, user_id)
    if kind not in OPEN_KINDS:
        raise BadRequest("kind must be open_data or open_code")
    if not url.strip():
        raise BadRequest("url required")
    ev: dict[str, Any] = {"url": url.strip()[:500], "sha256": sha256.lower(), "claimed_by": user_id,
                          "claimed_at": utcnow().isoformat()}
    try:
        from agora.modules.ipregistry import api as ip

        if not ip_record_id:
            raise BadRequest("an IP registry record id is required as evidence")
        rec = ip.get_record(db, ip_record_id, user_id)
        if rec is None or rec["kind"] != OPEN_KINDS[kind]:
            raise BadRequest(f"record must be a {OPEN_KINDS[kind]} record you can see")
        if rec["visibility"] != "public" or rec["license"] not in OPEN_LICENSES:
            raise BadRequest("record must be public with an open licence")
        if rec["owner_id"] not in author_ids(db, ms.id):
            raise BadRequest("record must be owned by an author")
        ev.update({"registry_checked": True, "ip_record_id": rec["id"], "sha256": rec["sha256"],
                   "record_seal_id": rec.get("seal_id"), "license": rec["license"]})
    except ImportError:
        if len(ev["sha256"]) != 64:
            raise BadRequest("sha256 of the shared artefact is required") from None
        ev["registry_checked"] = False
    b = _upsert(db, ms, kind, ev)
    assert b is not None
    return b


def refresh(db: Session, ms: PubManuscript) -> list[dict[str, Any]]:
    """Recompute the evidence-driven badges (peer reviewed, replicated) and return all current badges."""
    reviews = list(db.execute(select(PubReview).where(PubReview.manuscript_id == ms.id)).scalars())
    if reviews:
        _upsert(db, ms, "peer_reviewed", {"reviews": sorted(({"review_id": r.id, "doi": r.doi, "seal_id": r.seal_id,
                                                                "round": r.round, "recommendation": r.recommendation}
                                                               for r in reviews), key=lambda x: x["review_id"])})
    try:
        from agora.modules.missingpiece import api as mp

        got = mp.badges_for(db, "paper", ms.id)
    except ImportError:
        got = []
    if got:
        _upsert(db, ms, "replicated", {"source": "missingpiece", "subject_kind": "paper", "subject_id": ms.id,
                                       "badges": sorted(got)})
    return current(db, ms)


def current(db: Session, ms: PubManuscript) -> list[dict[str, Any]]:
    latest: dict[str, PubBadge] = {}
    for b in db.execute(select(PubBadge).where(PubBadge.manuscript_id == ms.id).order_by(PubBadge.created_at)).scalars():
        latest[b.kind] = b
    return [{"kind": b.kind, "evidence": b.evidence, "evidence_sha256": b.evidence_sha256, "seal_id": b.seal_id,
             "at": b.created_at.isoformat()} for b in latest.values()]


def for_manuscript(db: Session, manuscript_id: str) -> list[dict[str, Any]]:
    return refresh(db, get_manuscript(db, manuscript_id))
