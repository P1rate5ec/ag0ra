"""Local integrity screening: text overlap, duplicate figures, reference checks. No outside service is called.

`screen(db, ms, version)` returns {"similarity", "figures", "references", "flags", "scope"}. Results are advice for
a human editor, not a verdict; an outside service (Crossref Similarity Check, paper-mill screens) can still be
added through `clients.IntegrityScreen` and is reported separately as `external`.
"""
from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest

from . import integrity_figures as figs
from . import integrity_refs as refs
from . import integrity_text as text
from .common import authors_of
from .models import PubFigure, PubManuscript, PubVersion

OVERLAP_FLAG = 0.25  # share of this manuscript's shingles found in one earlier manuscript
CORPUS_LIMIT = 500
MAX_FIGURE_BYTES = 10_000_000
MAX_FIGURES = 50


def add_figure(db: Session, ms: PubManuscript, user_id: str, filename: str, data: bytes) -> PubFigure:
    if not data or len(data) > MAX_FIGURE_BYTES:
        raise BadRequest("image missing or larger than 10 MB")
    n = len(db.execute(select(PubFigure.id).where(PubFigure.manuscript_id == ms.id)).all())
    if n >= MAX_FIGURES:
        raise BadRequest("too many figures")
    try:
        d = figs.describe(data)
    except figs.BadImage as e:
        raise BadRequest(str(e)) from e
    row = PubFigure(manuscript_id=ms.id, filename=filename[:200], sha256=hashlib.sha256(data).hexdigest(),
                    phash=str(d["phash"]), width=int(d["width"]), height=int(d["height"]), uploaded_by=user_id)  # type: ignore[call-overload]
    db.add(row)
    db.flush()
    return row


def similarity(db: Session, ms: PubManuscript, version: PubVersion) -> dict[str, Any]:
    """Compare against the latest version of every other manuscript created before this one (earlier or equal id
    order is not meaningful, so created_at is used). Reports only ids, titles and scores, never other text."""
    mine = text.shingles(version.content)
    sig = text.minhash(mine)
    others = db.execute(select(PubManuscript).where(PubManuscript.id != ms.id, PubManuscript.created_at <= ms.created_at)
                        .order_by(PubManuscript.created_at.desc()).limit(CORPUS_LIMIT)).scalars().all()
    matches: list[dict[str, Any]] = []
    for o in others:
        v = db.execute(select(PubVersion).where(PubVersion.manuscript_id == o.id)
                       .order_by(PubVersion.number.desc()).limit(1)).scalar_one_or_none()
        if v is None:
            continue
        theirs = text.shingles(v.content)
        j = text.jaccard_estimate(sig, text.minhash(theirs))
        c = text.containment_estimate(j, len(mine), len(theirs))
        if c >= 0.1:
            matches.append({"manuscript_id": o.id, "title": o.title[:200], "same_group": o.group_id == ms.group_id,
                            "jaccard": round(j, 3), "contained": round(c, 3)})
    matches.sort(key=lambda m: -m["contained"])
    top = matches[0]["contained"] if matches else 0.0
    return {"status": "flagged" if top >= OVERLAP_FLAG else "ok", "compared_with": len(others), "max_overlap": top,
            "matches": matches[:10], "method": f"{text.SHINGLE}-word shingles, {text.PERMS}-permutation MinHash",
            "note": "Only manuscripts already in Agora are compared; this is not a web-wide plagiarism check."}


def figures(db: Session, ms: PubManuscript) -> dict[str, Any]:
    mine = list(db.execute(select(PubFigure).where(PubFigure.manuscript_id == ms.id)).scalars())
    others = list(db.execute(select(PubFigure).where(PubFigure.manuscript_id != ms.id)).scalars())
    known = [(f"{o.manuscript_id}:{o.filename}", o.phash) for o in others]
    dups: list[dict[str, Any]] = []
    for i, f in enumerate(mine):
        for label, d in figs.find_matches(f.phash, known):
            dups.append({"figure": f.filename, "matches": label, "distance": d, "scope": "other_manuscript"})
        for g in mine[i + 1:]:
            d = figs.distance(f.phash, g.phash)
            if d <= figs.MATCH_BITS:
                dups.append({"figure": f.filename, "matches": g.filename, "distance": d, "scope": "same_manuscript"})
    return {"status": "flagged" if dups else "ok", "count": len(mine), "duplicates": dups,
            "method": "64-bit DCT perceptual hash", "note": "Detects reuse and mild edits, not heavy manipulation."}


def references(db: Session, ms: PubManuscript) -> dict[str, Any]:
    names = [a.name for a in authors_of(db, ms.id)]
    own: set[str] = set()
    try:
        from agora.modules.integrations import api as integ

        for a in authors_of(db, ms.id):
            own |= {d for w in integ.works_for(db, a.user_id) if (d := w.get("doi"))}
    except ImportError:
        pass
    return refs.check(list(ms.references or []), names, own)


def screen(db: Session, ms: PubManuscript, version: PubVersion) -> dict[str, Any]:
    sim, fg, rf = similarity(db, ms, version), figures(db, ms), references(db, ms)
    flags = [f"similarity:{sim['max_overlap']}"] if sim["status"] == "flagged" else []
    flags += ["duplicate_figure"] if fg["status"] == "flagged" else []
    flags += rf["flags"]
    return {"similarity": sim, "figures": fg, "references": rf, "flags": flags, "scope": "local"}
