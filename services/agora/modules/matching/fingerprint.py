"""Build and store a person's research fingerprint from their profile and imported works."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.embeddings import embed_one, tokenize
from agora.core.models import User

from . import deps
from .models import Fingerprint

MAX_WORKS = 30
MAX_KEYWORDS = 20
INDEX_VERSION = 4  # 2: audit N4 (no private fields, public_vector); 3: own author key left out of coauthors;
# 4: unverified works feed the vector only (no co-authors, topics, fields or keywords from them).
# Older rows are rebuilt by api.reindex_stale.


def norm(label: str) -> str:
    return " ".join(str(label).lower().split())


def _norm_list(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        n = norm(v)
        if n and n not in out:
            out.append(n)
    return out


def _values_text(profile: dict) -> str:
    """Values only (no field labels), for keywords: "bio" or "topics" must never become a shared keyword."""
    parts: list[str] = []
    for key in ("bio", "fields", "methods", "topics", "open_questions"):
        val = profile.get(key) or []
        parts.append(" ".join(val) if isinstance(val, list) else str(val))
    return " ".join(p for p in parts if p)


def _key(k: object) -> str:
    """Author key in one comparable form: bare ORCID iD or source id, case-insensitive."""
    s = str(k).strip()
    for prefix in ("https://orcid.org/", "http://orcid.org/", "https://openalex.org/", "http://openalex.org/"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
    return s.lower()


def own_keys(orcid: str | None, works: list[dict], known: set[str] | None = None) -> set[str]:
    """The member's own author keys (normalised with `_key`), so they never count as their own co-author.

    Known identity: `known` (integrations.api.own_author_keys: connection account ids + signed-in ORCID iD) and the
    ORCID iD from sign-in (the OpenAlex client writes the ORCID when the author has one). Fallback heuristic for works
    that carry none of the known keys (e.g. an OpenAlex author whose page has no ORCID): the keys found on every one
    of them, when there are at least two. A frequent co-author on all of those works is then dropped too:
    under-counting is preferred to telling two people they share co-authors who are in fact themselves. One
    unidentified work alone cannot be resolved (left as is)."""
    ident = {_key(k) for k in (known or set()) if str(k).strip()} | ({_key(orcid)} if orcid else set())
    unidentified = [keys for keys in ({_key(k) for k in (w.get("coauthor_keys") or [])} for w in works)
                    if keys and not keys & ident]
    common = set.intersection(*unidentified) if len(unidentified) >= 2 else set()
    return ident | common


def get_fingerprint(db: Session, user_id: str) -> Fingerprint | None:
    return db.execute(select(Fingerprint).where(Fingerprint.user_id == user_id)).scalar_one_or_none()


def refresh(db: Session, user_id: str) -> Fingerprint | None:
    """Rebuild the fingerprint. Returns None (and removes any old one) for unknown, inactive or agent users."""
    user = db.get(User, user_id)
    fp = get_fingerprint(db, user_id)
    if user is None or user.status != "active" or user.is_agent:
        if fp is not None:
            db.delete(fp)
            db.flush()
        return None

    # Audit N4: only what the member lets matching use. Private fields never reach the vector or the labels, and a
    # member who marked every research field private is not indexed at all (no fallback to the raw profile).
    hidden = deps.hidden_from_matching(db, user_id)
    profile = {} if hidden else (deps.matchable_profile(db, user_id) or {})
    text = "" if hidden else deps.profile_text(db, user_id)
    works = [] if hidden else deps.works_for(db, user_id)[:MAX_WORKS]
    public_text = "" if hidden else deps.public_profile_text(db, user_id)

    fields = _norm_list(profile.get("fields"))
    topics = _norm_list(profile.get("topics"))
    coauthors: set[str] = set()
    work_texts: list[str] = []  # every work: the member's own vector (a newcomer with a claim still gets suggestions)
    verified_texts: list[str] = []  # verified works only: labels and keywords that other members may be shown
    # H1: an unverified work (identity claim, typed DOI, any non-ORCID source) is nobody's proof of authorship. It may
    # feed the vector, but never co-authors ("you share N co-authors"), topics, fields or keywords, which reach other
    # members as statements of fact (why lines, cards, Collision bridges). Missing flag = unverified (deps fails closed).
    verified = [w for w in works if w.get("unverified") is not True]
    for w in works:
        work_texts.append(f"{w.get('title') or ''}. {w.get('abstract') or ''}")
    for w in verified:
        verified_texts.append(f"{w.get('title') or ''}. {w.get('abstract') or ''}")
        for t in w.get("topics") or []:
            if isinstance(t, dict):
                if t.get("field") and norm(t["field"]) not in fields:
                    fields.append(norm(t["field"]))
                if t.get("name") and norm(t["name"]) not in topics:
                    topics.append(norm(t["name"]))
        coauthors |= {str(k) for k in (w.get("coauthor_keys") or [])}
    # A work lists all its authors, the member included: drop the member's own key, so two people who co-wrote a
    # paper alone are not told they "share 2 co-authors" (each keeps the other's key; once both own keys are known,
    # the pair's intersection holds only third people).
    mine = own_keys(user.orcid, verified, deps.own_author_keys(db, user_id))
    coauthors = {k for k in coauthors if _key(k) not in mine}

    methods = _norm_list(profile.get("methods"))
    oq = profile.get("open_questions") or []
    needs = sorted(set(tokenize(" ".join(oq) if isinstance(oq, list) else str(oq))))
    # Raw labels are used for ranking and hard rules; anything shown to another member is filtered again through
    # profile.api.visible_profile(other, viewer) (ranking.why_line, collision.bridge_line, search_people).
    full_text = " ".join([text, *work_texts]).strip()
    kw_text = " ".join([_values_text(profile), *verified_texts]).strip()
    keywords = [k for k, _ in Counter(tokenize(kw_text)).most_common(MAX_KEYWORDS)]

    if fp is None:
        fp = Fingerprint(user_id=user_id)
        db.add(fp)
    fp.vector = embed_one(full_text) if full_text else None
    # Free-text people search ranks on this vector only: what a signed-out stranger may see (no works, no
    # "matches"-level fields), so a typed query cannot confirm hidden attributes one guess at a time.
    fp.public_vector = embed_one(public_text) if public_text.strip() else None
    fp.index_version = INDEX_VERSION
    fp.fields = fields
    fp.methods = methods
    fp.topics = topics
    fp.keywords = keywords
    fp.coauthors = sorted(coauthors)
    fp.needs = needs
    fp.goals = _norm_list(profile.get("goals"))
    fp.languages = _norm_list(profile.get("languages"))
    fp.career_stage = norm(profile.get("career_stage") or "")
    fp.n_works = len(works)
    db.flush()
    events.publish(db, "matching.fingerprint_updated", {"user_id": user_id})
    return fp


def delete_for(db: Session, user_id: str) -> None:
    fp = get_fingerprint(db, user_id)
    if fp is not None:
        db.delete(fp)
        db.flush()
