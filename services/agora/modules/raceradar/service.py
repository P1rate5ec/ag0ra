"""Race Radar logic: fingerprints, the daily preprint watch (v1) and double-blind overlap between groups (v2)."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.db import cosine
from agora.core.embeddings import embed_one, get_embedder
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from .client import keyword_hashes
from .models import RadarAlert, RadarFingerprint, RadarOverlap, RadarRun

log = logging.getLogger("agora.raceradar")

MIN_KEYWORD_HASHES = 8
MAX_KEYWORD_HASHES = 500
SUBMISSIONS_PER_DAY = 5
MAX_ACTIVE = 10
MAX_ACTIVE_BLIND = 3
COOLDOWN = timedelta(days=7)  # no new blind fingerprints for a group after an overlap involved it
CONSENT_WINDOW = timedelta(days=14)
PREPRINT_THRESHOLD = 0.55
OVERLAP_THRESHOLD = 0.7
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DISCLAIMER = ("No alert does not mean nobody is working on this: Race Radar only sees groups and preprints it "
              "knows about, and only above a similarity threshold.")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def score(vec_a: list[float], hashes_a: list[str], vec_b: list[float], hashes_b: list[str]) -> float:
    """Internal similarity in [0, 1]; never returned to clients."""
    cos = max(0.0, cosine(vec_a, vec_b))
    sa, sb = set(hashes_a), set(hashes_b)
    kw = len(sa & sb) / min(len(sa), len(sb)) if sa and sb else 0.0
    return 0.7 * cos + 0.3 * kw


def _fp_out(fp: RadarFingerprint) -> dict:
    return {"id": fp.id, "group_id": fp.group_id, "label": fp.label, "categories": fp.categories, "blind": fp.blind,
            "active": fp.active, "keyword_count": len(fp.keyword_hashes or []),
            "created_at": fp.created_at.isoformat() if fp.created_at else None}


def register(db: Session, group_id: str, user_id: str, vector: list[float], hashes: list[str], categories: list[str],
             label: str = "", blind: bool = False, now: datetime | None = None) -> dict:
    core_groups.require_group_admin(db, group_id, user_id)
    now = now or utcnow()
    dim = get_embedder().dim
    if len(vector) != dim:
        raise BadRequest(f"vector must have {dim} dimensions (use the published embedder)")
    if not math.isfinite(sum(vector)) or math.sqrt(sum(x * x for x in vector)) < 0.5:
        raise BadRequest("vector must be a normalised embedding")
    hashes = sorted({h.lower() for h in hashes})
    if len(hashes) < MIN_KEYWORD_HASHES or len(hashes) > MAX_KEYWORD_HASHES or not all(HEX64.match(h) for h in hashes):
        raise BadRequest(f"between {MIN_KEYWORD_HASHES} and {MAX_KEYWORD_HASHES} SHA-256 keyword hashes are required")
    cats = [c.strip()[:32] for c in categories if c.strip()][:5]
    recent = db.execute(select(func.count()).select_from(RadarFingerprint).where(
        RadarFingerprint.group_id == group_id, RadarFingerprint.created_at >= now - timedelta(days=1))).scalar_one()
    if recent >= SUBMISSIONS_PER_DAY:
        raise HTTPException(status_code=429, detail=f"at most {SUBMISSIONS_PER_DAY} fingerprints per day")
    active = list(db.execute(select(RadarFingerprint).where(RadarFingerprint.group_id == group_id,
                                                            RadarFingerprint.active.is_(True))).scalars())
    if len(active) >= MAX_ACTIVE:
        raise Conflict(f"at most {MAX_ACTIVE} active fingerprints; retire one first")
    if blind:
        if sum(1 for f in active if f.blind) >= MAX_ACTIVE_BLIND:
            raise Conflict(f"at most {MAX_ACTIVE_BLIND} active double-blind fingerprints")
        last = db.execute(select(func.max(RadarOverlap.detected_at)).where(
            or_(RadarOverlap.group_a == group_id, RadarOverlap.group_b == group_id))).scalar_one()
        if last is not None and _aware(last) > now - COOLDOWN:
            raise HTTPException(status_code=429, detail="cool-down: no new double-blind fingerprints for 7 days after an overlap")
    fp = RadarFingerprint(group_id=group_id, created_by=user_id, label=label.strip()[:80], vector=[float(x) for x in vector],
                          keyword_hashes=hashes, categories=cats, blind=blind, active=True)
    fp.created_at = now
    db.add(fp)
    db.flush()
    return _fp_out(fp)


def list_fingerprints(db: Session, group_id: str, user_id: str) -> list[dict]:
    core_groups.require_member(db, group_id, user_id)
    rows = db.execute(select(RadarFingerprint).where(RadarFingerprint.group_id == group_id)).scalars()
    return [_fp_out(f) for f in rows]


def retire(db: Session, fingerprint_id: str, user_id: str) -> dict:
    fp = db.get(RadarFingerprint, fingerprint_id)
    if fp is None or not core_groups.is_member(db, fp.group_id, user_id):
        raise NotFound("fingerprint not found")
    core_groups.require_group_admin(db, fp.group_id, user_id)
    fp.active = False
    fp.vector = None  # forget the vector; hashes kept only as a count is useless, so drop them too
    fp.keyword_hashes = []
    db.flush()
    return _fp_out(fp)


def alerts(db: Session, group_id: str, user_id: str) -> dict:
    core_groups.require_member(db, group_id, user_id)
    rows = db.execute(select(RadarAlert).where(RadarAlert.group_id == group_id)
                      .order_by(RadarAlert.created_at.desc())).scalars()
    return {"disclaimer": DISCLAIMER,
            "alerts": [{"id": a.id, "fingerprint_id": a.fingerprint_id, "paper": a.paper,
                        "label": str((a.paper or {}).get("title") or (a.paper or {}).get("doi") or "Possible overlap"),
                        "created_at": a.created_at.isoformat() if a.created_at else None} for a in rows]}


def _last_run(db: Session, kind: str) -> datetime | None:
    v = db.execute(select(func.max(RadarRun.ran_at)).where(RadarRun.kind == kind)).scalar_one()
    return _aware(v) if v else None


def _notify_group(db: Session, group_id: str, kind: str, title: str, body: str, data: dict) -> None:
    for uid in core_groups.member_ids(db, group_id, humans_only=True):
        notify(db, uid, kind, title, body, data)


def run_preprint_watch(db: Session, now: datetime | None = None) -> dict:
    """Daily job (v1): compare new arXiv preprints with active fingerprints; alert only the owning group."""
    now = now or utcnow()
    since = _last_run(db, "preprint") or now - timedelta(days=1)
    fps = list(db.execute(select(RadarFingerprint).where(RadarFingerprint.active.is_(True))).scalars())
    by_cat: dict[str, list[RadarFingerprint]] = {}
    for fp in fps:
        for c in fp.categories or []:
            by_cat.setdefault(c, []).append(fp)
    try:
        from agora.modules.integrations import api as integrations
    except ImportError:
        integrations = None  # type: ignore[assignment]
    checked, sent = 0, 0
    for cat, cat_fps in by_cat.items():
        papers = integrations.new_arxiv_papers(cat, since) if integrations else []
        for paper in papers:
            checked += 1
            text = f"{paper.get('title', '')} {paper.get('abstract', '')}"
            pvec, phash = embed_one(text), keyword_hashes(text)
            key = str(paper.get("arxiv_id") or paper.get("doi") or paper.get("url") or paper.get("title", ""))[:300]
            for fp in cat_fps:
                if fp.vector is None or score(fp.vector, fp.keyword_hashes, pvec, phash) < PREPRINT_THRESHOLD:
                    continue
                dup = db.execute(select(RadarAlert.id).where(RadarAlert.fingerprint_id == fp.id,
                                                             RadarAlert.paper_key == key)).first()
                if dup:
                    continue
                public = {k: paper.get(k) for k in ("title", "authors", "url", "arxiv_id", "doi", "year")}
                db.add(RadarAlert(group_id=fp.group_id, fingerprint_id=fp.id, paper_key=key, paper=public))
                _notify_group(db, fp.group_id, "raceradar.preprint", "A new preprint looks close to one of your drafts",
                              "Only your group sees this alert.", {"group_id": fp.group_id})
                sent += 1
    db.add(RadarRun(kind="preprint", ran_at=now, checked=checked))
    db.flush()
    return {"checked": checked, "alerts": sent}


def _seal(db: Session, overlap: RadarOverlap, event: str, now: datetime) -> None:
    record = {"overlap_id": overlap.id, "event": event, "at": now.isoformat(),
              "fingerprints": sorted([overlap.fingerprint_a, overlap.fingerprint_b])}
    digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    try:
        from agora.modules.seal import api as seal

        s = seal.seal_hash(db, "raceradar", digest, "raceradar.overlap", meta={"event": event})
        overlap.seal_ids = [*(overlap.seal_ids or []), s.get("id")]
    except Exception:
        log.exception("could not seal race radar audit record")


def run_overlap_check(db: Session, now: datetime | None = None) -> dict:
    """Daily job (v2): double-blind comparison between opted-in fingerprints of different groups."""
    now = now or utcnow()
    fps = list(db.execute(select(RadarFingerprint).where(RadarFingerprint.active.is_(True),
                                                         RadarFingerprint.blind.is_(True))).scalars())
    found = 0
    for i, a in enumerate(fps):
        for b in fps[i + 1:]:
            if a.group_id == b.group_id or a.vector is None or b.vector is None:
                continue
            if score(a.vector, a.keyword_hashes, b.vector, b.keyword_hashes) < OVERLAP_THRESHOLD:
                continue
            exists = db.execute(select(RadarOverlap.id).where(or_(
                (RadarOverlap.fingerprint_a == a.id) & (RadarOverlap.fingerprint_b == b.id),
                (RadarOverlap.fingerprint_a == b.id) & (RadarOverlap.fingerprint_b == a.id)))).first()
            if exists:
                continue
            ov = RadarOverlap(fingerprint_a=a.id, fingerprint_b=b.id, group_a=a.group_id, group_b=b.group_id,
                              detected_at=now, window_ends_at=now + CONSENT_WINDOW, status="pending")
            db.add(ov)
            db.flush()
            _seal(db, ov, "detected", now)
            # Both groups are told in the same transaction, with the same text and timestamp.
            for gid in (a.group_id, b.group_id):
                _notify_group(db, gid, "raceradar.overlap", "Another group is working on something similar",
                              "An unnamed group's private work closely overlaps one of your drafts. Names are shared "
                              "only if both groups agree.", {"overlap_id": ov.id, "group_id": gid})
            found += 1
    expired = 0
    for ov in db.execute(select(RadarOverlap).where(RadarOverlap.status == "pending")).scalars():
        if _aware(ov.window_ends_at) <= now:
            ov.status = "expired"
            _seal(db, ov, "expired", now)
            expired += 1
    db.add(RadarRun(kind="overlap", ran_at=now, checked=len(fps)))
    db.flush()
    return {"overlaps": found, "expired": expired}


def run_daily(db: Session, now: datetime | None = None) -> dict:
    return {"preprint": run_preprint_watch(db, now), "overlap": run_overlap_check(db, now)}


def _side(ov: RadarOverlap, group_id: str) -> str:
    return "a" if ov.group_a == group_id else "b"


def _overlap_out(db: Session, ov: RadarOverlap, group_id: str) -> dict:
    side = _side(ov, group_id)
    out = {"id": ov.id, "status": ov.status, "window_ends_at": _aware(ov.window_ends_at).isoformat(),
           "your_fingerprint_id": ov.fingerprint_a if side == "a" else ov.fingerprint_b,
           "your_consent": ov.consent_a if side == "a" else ov.consent_b, "disclaimer": DISCLAIMER}
    if ov.status == "revealed":
        other = ov.group_b if side == "a" else ov.group_a
        g = core_groups.get_group(db, other)
        out["other_group"] = {"id": g.id, "name": g.name}
    return out


def overlaps(db: Session, group_id: str, user_id: str) -> list[dict]:
    core_groups.require_member(db, group_id, user_id)
    rows = db.execute(select(RadarOverlap).where(or_(RadarOverlap.group_a == group_id, RadarOverlap.group_b == group_id))
                      .order_by(RadarOverlap.detected_at.desc())).scalars()
    return [_overlap_out(db, ov, group_id) for ov in rows]


def consent(db: Session, overlap_id: str, group_id: str, user_id: str, agree: bool, now: datetime | None = None) -> dict:
    now = now or utcnow()
    ov = db.get(RadarOverlap, overlap_id)
    if ov is None or group_id not in (ov.group_a, ov.group_b):
        raise NotFound("overlap not found")
    core_groups.require_group_admin(db, group_id, user_id)
    if ov.status != "pending":
        raise Conflict(f"overlap is {ov.status}")
    if _aware(ov.window_ends_at) <= now:
        ov.status = "expired"
        _seal(db, ov, "expired", now)
        db.flush()
        raise Conflict("the consent window has closed")
    if _side(ov, group_id) == "a":
        ov.consent_a = agree
    else:
        ov.consent_b = agree
    if not agree:
        ov.status = "declined"
        _seal(db, ov, "declined", now)
    elif ov.consent_a and ov.consent_b:
        ov.status = "revealed"
        _seal(db, ov, "revealed", now)
        for gid in (ov.group_a, ov.group_b):
            _notify_group(db, gid, "raceradar.revealed", "Both groups agreed to meet",
                          "You can now see which group overlaps with your work.", {"overlap_id": ov.id, "group_id": gid})
    db.flush()
    return _overlap_out(db, ov, group_id)
