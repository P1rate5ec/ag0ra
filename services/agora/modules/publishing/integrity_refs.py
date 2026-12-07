"""Reference checks: DOI syntax, duplicate references, self-citation ratio. Local only; never resolves a DOI online."""
from __future__ import annotations

import re

DOI_STRICT = re.compile(r"^10\.\d{4,9}/[^\s]+$", re.IGNORECASE)
_DOI_FIND = re.compile(r"(?:doi\.org/|doi:\s*|\b)(10\.[^\s,;<>\"]+)", re.IGNORECASE)
_NON = re.compile(r"[^a-z0-9]+")
SELF_RATIO_FLAG = 0.3
SELF_MIN_REFS = 5


def extract_doi(ref: str) -> str | None:
    m = _DOI_FIND.search(ref)
    return m.group(1).rstrip(".)]") if m else None


def normalise_doi(doi: str) -> str:
    return doi.lower()


def _norm_text(ref: str) -> str:
    return _NON.sub("", ref.lower())


def surnames(names: list[str]) -> set[str]:
    return {n.strip().split()[-1].lower() for n in names if n.strip() and len(n.strip().split()[-1]) >= 3}


def check(refs: list[str], author_names: list[str], own_dois: set[str] | None = None) -> dict[str, object]:
    own = {normalise_doi(d) for d in (own_dois or set())}
    sn = surnames(author_names)
    invalid: list[dict[str, object]] = []
    seen: dict[str, int] = {}
    dups: list[dict[str, object]] = []
    selfc = 0
    with_doi = 0
    for i, ref in enumerate(refs):
        doi = extract_doi(ref)
        if doi is not None:
            with_doi += 1
            if not DOI_STRICT.match(doi):
                invalid.append({"index": i, "doi": doi[:120]})
        key = normalise_doi(doi) if doi and DOI_STRICT.match(doi) else _norm_text(ref)
        if key in seen:
            dups.append({"index": i, "same_as": seen[key]})
        else:
            seen[key] = i
        words = set(re.findall(r"[a-z]+", ref.lower()))
        if (doi and normalise_doi(doi) in own) or (sn & words):
            selfc += 1
    n = len(refs)
    ratio = round(selfc / n, 3) if n else 0.0
    flags = []
    if invalid:
        flags.append("invalid_doi")
    if dups:
        flags.append("duplicate_reference")
    if n >= SELF_MIN_REFS and ratio > SELF_RATIO_FLAG:
        flags.append("high_self_citation")
    return {"status": "flagged" if flags else "ok", "flags": flags, "count": n, "with_doi": with_doi,
            "invalid_dois": invalid, "duplicates": dups, "self_citations": selfc, "self_citation_ratio": ratio,
            "note": "DOI syntax only; DOIs are not resolved. Self-citation is matched by author surname and own works."}
